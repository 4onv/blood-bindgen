"""The C side: constants are evaluated by C, and struct values are built by C."""

import os
import pathlib
import re
import subprocess
import tempfile

from .model import Array, Constant, Failure, Member, Record, Storage, has_storage

MAKER_PREFIX = "bindgen_make_"
CHECKER_PREFIX = "bindgen_check_"
SIGNED = ("i8", "i16", "i32", "i64", "long", "ssize_t", "off_t")

PRINTERS = r"""
#include <stdio.h>
#include <string.h>
#undef main
// Every name here has a prefix: a macro of the header may be called `n` or `v`.
#define BINDGEN_PRINTER(name, type, format) \
    static void bindgen_##name(const char *bindgen_n, type bindgen_v) { \
        printf(#name " %s %" format "\n", bindgen_n, bindgen_v); }
BINDGEN_PRINTER(i8, signed char, "d")
BINDGEN_PRINTER(u8, unsigned char, "u")
BINDGEN_PRINTER(i16, short, "d")
BINDGEN_PRINTER(u16, unsigned short, "u")
BINDGEN_PRINTER(bool, _Bool, "d")
BINDGEN_PRINTER(i32, int, "d")
BINDGEN_PRINTER(u32, unsigned, "u")
BINDGEN_PRINTER(i64, long long, "lld")
BINDGEN_PRINTER(u64, unsigned long long, "llu")
// Floats travel as their bits, so that no digit, sign or NaN payload is lost.
static void bindgen_f32(const char *bindgen_n, float bindgen_v) {
    unsigned bindgen_b; memcpy(&bindgen_b, &bindgen_v, 4); printf("f32 %s %u\n", bindgen_n, bindgen_b); }
static void bindgen_f64(const char *bindgen_n, double bindgen_v) {
    unsigned long long bindgen_b; memcpy(&bindgen_b, &bindgen_v, 8); printf("f64 %s %llu\n", bindgen_n, bindgen_b); }
// A second argument is an error: `#define RGB 1, 2, 3` is not one value.
static void bindgen_one(_Bool bindgen_v) {}
// `+ 0` promotes the narrow types that a cast gives, so they are matched first.
#define BINDGEN_NUMBER(n, x) { (void)sizeof((bindgen_one(x), 0)); static __typeof__((x) + 0) bindgen_k = (x); \
    _Generic((x), char: bindgen_i8, signed char: bindgen_i8, unsigned char: bindgen_u8, short: bindgen_i16, \
    unsigned short: bindgen_u16, _Bool: bindgen_bool, default: _Generic(bindgen_k, int: bindgen_i32, \
    unsigned: bindgen_u32, long: bindgen_i64, long long: bindgen_i64, unsigned long: bindgen_u64, \
    unsigned long long: bindgen_u64, float: bindgen_f32, double: bindgen_f64))(n, bindgen_k); }
// Only a string literal can initialize an array.
#define BINDGEN_STRING(n, x) { (void)sizeof(x); static const char bindgen_k[] = x; printf("string %s ", n); \
    for (unsigned long bindgen_i = 0; bindgen_i + 1 < sizeof bindgen_k; bindgen_i++) \
        printf("%02x", (unsigned char)bindgen_k[bindgen_i]); puts(""); }
int main(void) {
"""


def evaluate_constants(header: str, cflags: list[str], names: list[str]):
    """Returns ([Constant], {rejected_name: why}). C computes every value and its type."""
    values, lines = {}, {}
    for macro in ("BINDGEN_NUMBER", "BINDGEN_STRING"):
        left = [n for n in names if n not in values]
        for line in print_constants(header, cflags, left, macro).splitlines():
            kind, name, value = (line.split(" ", 2) + [""])[:3]
            values[name] = Constant(name, kind, bytes.fromhex(value) if kind == "string" else int(value))
            lines.setdefault(macro, {})[name] = line
    # A second time, as if from another file, line and day: `__LINE__` and friends are not constants.
    moved = set()
    for macro, first in lines.items():
        again = print_constants(header, cflags, list(first), macro, moved=True).splitlines()
        moved |= {n for n, line in first.items() if line not in again}
    rejected = rejection_reasons(header, cflags, [n for n in names if n not in values])
    rejected |= dict.fromkeys([n for n in names if n in moved], "depends on where it is used")
    return [values[n] for n in names if n in values and n not in moved], rejected


def print_constants(header: str, cflags: list[str], names: list[str], macro: str, moved: bool = False) -> str:
    """Compile one line per name, drop the lines that fail, and run the rest."""
    head = f'#include "{header}"\n' + PRINTERS
    env = None
    if moved:
        epoch = "86401" if os.environ.get("SOURCE_DATE_EPOCH") == "0" else "0"
        env = {**os.environ, "SOURCE_DATE_EPOCH": epoch}
    with tempfile.TemporaryDirectory() as tmp:
        source, program = pathlib.Path(tmp, "constants.c"), f"{tmp}/constants"
        # Moved, the lines are in an included file: another `__INCLUDE_LEVEL__`, `__FILE__` and `__LINE__`.
        lines_file = pathlib.Path(tmp, "elsewhere.h") if moved else source
        first_line = 9000 if moved else head.count("\n") + 1
        while names:
            body = "".join(f'{macro}("{n}", {n})\n' for n in names) + "return 0; }\n"
            if moved:
                source.write_text(head + '(void)__COUNTER__;\n#include "elsewhere.h"\n')
                lines_file.write_text("#line 9000\n" + body)
            else:
                source.write_text(head + body)
            r = subprocess.run(
                ["clang", "-w", "-ferror-limit=0", *cflags, str(source), "-o", program],
                capture_output=True,
                text=True,
                env=env,
            )
            if r.returncode == 0:
                return subprocess.run([program], capture_output=True, text=True, check=True).stdout
            errors = re.findall(rf"{re.escape(str(lines_file))}:(\d+):\d+: error", r.stderr)
            bad = {int(m) - first_line for m in errors}
            good = [n for i, n in enumerate(names) if i not in bad]
            if len(good) == len(names):
                raise Failure(
                    "could not evaluate constants",
                    "check that the header compiles on its own with clang",
                    r.stderr.replace(tmp, "<tmp>").strip().splitlines()[-10:],
                )
            names = good
    return ""


# Why a macro is not a constant: the first test that compiles names it. Each asks C about the macro `x`.
REASONS = (
    ("type", "__builtin_types_compatible_p({x}, {x})"),
    ("function alias", "__builtin_types_compatible_p(__typeof__({x}), __typeof__(*({x})))"),
    ("wide string", '_Generic(&({x})[0], int *: 1, unsigned *: 1, unsigned short *: 1) && sizeof("" {x})'),
    ("initializer list", "sizeof((int[]) {{{x}}}) > sizeof(int)"),  # `#define OID 1, 2`
    ("pointer", "__builtin_classify_type({x}) == 5"),
    ("long double", "_Generic(({x}), long double: 1)"),
    ("unsupported number type", "_Generic(({x}) + 0, __int128: 1, unsigned __int128: 1, default: 0)"),
    (
        "unsupported number type",  # not float or double: one that is rejected is just not constant
        "_Generic(({x}), float: 0, double: 0, "
        "default: __builtin_classify_type({x}) == 8 || __builtin_classify_type({x}) == 9)",
    ),
    ("struct or union value", "__builtin_classify_type({x}) == 12 || __builtin_classify_type({x}) == 13"),
    ("void expression", "__builtin_types_compatible_p(__typeof__({x}), void)"),
    ("not a constant", "sizeof(__typeof__({x}))"),
    ("initializer list", "sizeof((int[]) {x})"),
)


def defined(header: str, cflags: list[str], names: list[str]) -> set[str]:
    """The names that are still macros after the header: `#undef` removes one."""
    tests = "".join(f"#ifdef {n}\nbindgen_defined_{n}\n#endif\n" for n in names)
    return set(re.findall(r"^bindgen_defined_(\S+)$", preprocess(f'#include "{header}"\n{tests}', cflags), re.M))


def rejection_reasons(header: str, cflags: list[str], names: list[str]) -> dict[str, str]:
    reasons = {}
    for why, test in REASONS:
        left = [n for n in names if n not in reasons]
        reasons |= dict.fromkeys(compiling(header, cflags, left, test), why)
    return {n: reasons.get(n, "not a value") for n in names}


def compiling(header: str, cflags: list[str], names: list[str], test: str) -> list[str]:
    """The names for which `_Static_assert(test)` compiles."""
    head = f'#include "{header}"\n'
    first_line = head.count("\n")
    while names:
        source = head + "".join(f'_Static_assert({test.format(x=n)}, "");\n' for n in names)
        r = subprocess.run(
            ["clang", "-w", "-ferror-limit=0", *cflags, "-fsyntax-only", "-x", "c", "-"],
            input=source,
            capture_output=True,
            text=True,
        )
        if r.returncode == 0:
            break
        bad = {int(m) - first_line - 1 for m in re.findall(r"<stdin>:(\d+):\d+: error", r.stderr)}
        good = [n for i, n in enumerate(names) if i not in bad]
        names = good if len(good) < len(names) else []
    return names


def fill(size: int, kind: str, k: int) -> int:
    """A value that uses every byte and the sign bit, so a narrower type or a wrong sign cannot match."""
    v = int.from_bytes(bytes([0x81] + list(range(2, size)) + [k])[-size:], "big") if size > 1 else 0x80 + k % 100
    return v - (1 << 8 * size) if kind in SIGNED else v


def has_bool(structs, t) -> bool:
    if isinstance(t, Array):
        return has_bool(structs, t.element)
    if isinstance(t, Record):
        return any(has_bool(structs, x) for _, x in structs[t.name].fields)
    return getattr(t, "kind", "") == "bool"


def patterns(k: int, width: int, signed: bool, bits: int) -> tuple:
    """The values of the k-th bit-field, one per round: all ones where bit r of k is set, the inverse, 1, the sign,
    and different bytes, so that no two parts of a wide value can trade places."""
    ones, top = (1 << width) - 1, 1 << (width - 1)
    raw = [ones * (k >> r & 1) for r in range(bits)]
    raw += [ones ^ v for v in raw] + [1, top, fill(8, "u64", k % 256) & ones]
    return tuple(v - (1 << width) if signed and v & top else v for v in raw)


def case_count(structs, t) -> int:
    """How many values it takes to set every member of every union in a type."""
    if isinstance(t, Array):
        return case_count(structs, t.element)
    if isinstance(t, Record):
        s = structs[t.name]
        counts = [case_count(structs, x) for _, x in s.fields]
        return sum(counts) if s.union else max(counts)
    return 1


def cases(structs, struct):
    """For each case, every checked member of a struct as (path, C path, type, value).

    A path is a list of field names (str), array indexes (int) and accessors (Member). The value of an integer
    behind an accessor is a tuple, with one value per round. A union has one member in each case.
    """
    return [leaves(structs, struct, case) for case in range(case_count(structs, Record(struct.name)))]


def leaves(structs, struct, case: int):
    out, k = [], 0

    def walk(path, c_path, t, n, width=0):
        nonlocal k
        if isinstance(t, Array):
            # Every element of a short array; the ends of a long one. Blood traps on a bool that is not 0 or 1.
            whole = t.count <= 8 or has_bool(structs, t.element)
            for i in range(t.count) if whole else (0, t.count - 1):
                walk([*path, i], [*c_path, i], t.element, n, width)
        elif isinstance(t, Record):
            record(path, c_path, structs[t.name], n)
        else:
            k = k % 100 + 1
            kind = getattr(t, "kind", "address")
            # A bool has room for one bit, so it gets the bits of k over several rounds.
            value = k if kind in ("bool", "f32", "f64") else fill(t.size, kind, k)
            # A bit-field gets its values below, when the number of them is known.
            out.append(
                (path, c_path, t, (width,) if width and kind not in ("bool", "f32", "f64", "address") else value)
            )

    def record(path, c_path, s, n):
        fields = s.fields
        if s.union:
            n %= case_count(structs, Record(s.name))
            for field in s.fields:
                count = case_count(structs, field[1])
                if n < count:
                    fields = [field]
                    break
                n -= count
        for name, inner in fields:
            if not isinstance(inner, Storage):
                walk([*path, name], c_path if name in s.unnamed else [*c_path, name], inner, n)
        for m in s.members:
            walk([*path, m], [*c_path, m], m.type, n, m.width)

    record([], [], struct, case)
    fields = [i for i, (*_, value) in enumerate(out) if isinstance(value, tuple)]
    for number, i in enumerate(fields, 1):
        path, c_path, t, (width,) = out[i]
        out[i] = path, c_path, t, patterns(number, width, t.kind in SIGNED, len(fields).bit_length())
    return out


def member_of(path) -> str:
    return "".join(f"[{p}]" if isinstance(p, int) else f".{getattr(p, 'name', p)}" for p in path)


def case_name(struct, case: int) -> str:
    # No C name starts with a digit, so these cannot collide.
    return f"{case}_{struct.name}" if case else struct.name


def c_literal(v: int) -> str:
    return f"{v}ull" if v >= 0 else f"({v + 1}ll - 1)"


def c_value(t, value) -> str:
    """The expected value of a leaf, as a C expression of `round`."""
    if isinstance(value, tuple):
        values = ", ".join(map(c_literal, value))
        return f"(((const unsigned long long[]){{{values}}})[round % {len(value)}])"
    return f"(({value} >> round) & 1)" if getattr(t, "kind", "") == "bool" else c_literal(value)


def makers(header: str, structs) -> str:
    """probe.c: one function per struct that makes it with a distinct value in each member.

    A struct with storage also gets a function that returns the first member that differs.
    """
    out = [f'#include "{header}"', "#include <string.h>"]
    for s in structs.values():
        if s.c_name is None:
            continue
        stored = has_storage(structs, Record(s.name))
        for case, checked in enumerate(cases(structs, s)):
            sets, checks, name = [], [], case_name(s, case)
            for n, (_, path, t, value) in enumerate(checked, 1):
                member, expected = member_of(path), c_value(t, value)
                address = getattr(t, "kind", "address") == "address"
                if any(isinstance(p, Member) for p in path):
                    # A bit-field has no __typeof__ and no address. The struct that owns it may be const,
                    # so write a copy, which `__auto_type` makes without the const.
                    at = next(i for i, p in enumerate(path) if isinstance(p, Member))
                    owner, inner = "s" + member_of(path[:at]), member_of(path[at:])
                    cast = f"(__typeof__(o{inner}))" if address else ""
                    sets.append(
                        f"  {{ __auto_type o = {owner}; o{inner} = {cast}{expected}; "
                        f"memcpy((void *)&{owner}, &o, sizeof o); }}"
                    )
                else:
                    # memcpy, because the member may be const.
                    sets.append(
                        f"  {{ __typeof__(s{member}) v = (__typeof__(s{member})){expected}; "
                        f"memcpy((void *)&s{member}, &v, sizeof v); }}"
                    )
                read = f"(unsigned long long)(*p){member}" if address else f"(*p){member}"
                checks.append(f"  if ({read} != {expected}) return {n};")
            body = f"  {s.c_name} s; memset(&s, 0xAA, sizeof s);\n" + "\n".join(sets)
            if stored:
                out.append(
                    f"void {MAKER_PREFIX}{name}({s.c_name} *out, int round) {{\n{body}\n"
                    "  memcpy((void *)out, &s, sizeof s);\n}"
                )
                out.append(
                    f"int {CHECKER_PREFIX}{name}(const {s.c_name} *p, int round) {{\n"
                    + "\n".join(checks)
                    + "\n  return 0;\n}"
                )
            else:
                out.append(f"{s.c_name} {MAKER_PREFIX}{name}(int round) {{\n{body}\n  return s;\n}}")
    return "\n".join(out) + "\n"


def compile_c(source: str, *args: str, env: dict | None = None) -> str:
    command = ["clang", "-w", *args, "-x", "c", "-", "-o", "-"]
    r = subprocess.run(command, input=source, capture_output=True, text=True, env=env)
    if r.returncode:
        raise Failure(
            "clang could not compile the checks",
            "check that the header compiles on its own with clang",
            r.stderr.strip().splitlines()[-10:],
        )
    return r.stdout


def preprocess(source: str, cflags: list[str], env: dict | None = None) -> str:
    return compile_c(source, "-E", "-P", *cflags, env=env)


def declarations_ir(header: str, cflags: list[str], names: list[str], prototypes: str = "") -> str:
    """LLVM IR in which clang declares every function."""
    # A macro may have the name of the function: `#define SDL_memcpy memcpy`.
    undefine = "\n".join(f"#undef {n}" for n in names)
    table = ", ".join(f"(void *){n}" for n in names)
    source = f'#include "{header}"\n{prototypes}{undefine}\nvoid *bindgen_table[] = {{{table}}};\n'
    return compile_c(source, "-S", "-emit-llvm", "-O0", *cflags)
