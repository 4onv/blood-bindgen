"""The C side: constants are evaluated by C, and struct values are built by C."""

import os
import pathlib
import re
import subprocess
import tempfile

from .model import Array, Constant, Failure, Record

MAKER_PREFIX = "bindgen_make_"
SIGNED = ("i8", "i16", "i32", "i64", "long", "ssize_t", "off_t")

PRINTERS = r"""
#include <stdio.h>
#include <string.h>
static void bindgen_i8(const char *n, signed char v) { printf("i8 %s %d\n", n, v); }
static void bindgen_u8(const char *n, unsigned char v) { printf("u8 %s %u\n", n, v); }
static void bindgen_i16(const char *n, short v) { printf("i16 %s %d\n", n, v); }
static void bindgen_u16(const char *n, unsigned short v) { printf("u16 %s %u\n", n, v); }
static void bindgen_bool(const char *n, _Bool v) { printf("bool %s %d\n", n, v); }
// Floats travel as their bits, so that no digit, sign or NaN payload is lost.
static void bindgen_f32(const char *n, float v) { unsigned b; memcpy(&b, &v, 4); printf("f32 %s %u\n", n, b); }
static void bindgen_f64(const char *n, double v) {
    unsigned long long b; memcpy(&b, &v, 8); printf("f64 %s %llu\n", n, b); }
static void bindgen_i32(const char *n, int v) { printf("i32 %s %d\n", n, v); }
static void bindgen_u32(const char *n, unsigned v) { printf("u32 %s %u\n", n, v); }
static void bindgen_i64(const char *n, long long v) { printf("i64 %s %lld\n", n, v); }
static void bindgen_u64(const char *n, unsigned long long v) { printf("u64 %s %llu\n", n, v); }
// `+ 0` promotes the narrow types that a cast gives, so they are matched first.
#define BINDGEN_NUMBER(n, x) { static __typeof__((x) + 0) k = (x); _Generic((x), char: bindgen_i8, \
    signed char: bindgen_i8, unsigned char: bindgen_u8, short: bindgen_i16, unsigned short: bindgen_u16, \
    _Bool: bindgen_bool, default: _Generic(k, int: bindgen_i32, unsigned: bindgen_u32, long: bindgen_i64, \
    long long: bindgen_i64, unsigned long: bindgen_u64, unsigned long long: bindgen_u64, \
    float: bindgen_f32, double: bindgen_f64))(n, k); }
// Only a string literal can initialize an array.
#define BINDGEN_STRING(n, x) { (void)sizeof(x); static const char k[] = x; printf("string %s ", n); \
    for (unsigned long i = 0; i + 1 < sizeof k; i++) printf("%02x", (unsigned char)k[i]); puts(""); }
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
        head, env = head + '#line 9000 "elsewhere.h"\n', {**os.environ, "SOURCE_DATE_EPOCH": "0"}
    first_line = head.count("\n")
    with tempfile.TemporaryDirectory() as tmp:
        source, program = pathlib.Path(tmp, "constants.c"), f"{tmp}/constants"
        while names:
            source.write_text(head + "".join(f'{macro}("{n}", {n})\n' for n in names) + "return 0; }\n")
            r = subprocess.run(
                ["clang", "-w", "-ferror-limit=0", *cflags, str(source), "-o", program],
                capture_output=True,
                text=True,
                env=env,
            )
            if r.returncode == 0:
                return subprocess.run([program], capture_output=True, text=True, check=True).stdout
            bad = {int(m) - first_line - 1 for m in re.findall(r"constants\.c:(\d+):\d+: error", r.stderr)}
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
    ("pointer", "__builtin_classify_type({x}) == 5"),
    ("long double", "_Generic(({x}), long double: 1)"),
    ("unsupported number type", "_Generic(({x}) + 0, __int128: 1, unsigned __int128: 1, default: 0)"),
    ("unsupported number type", "__builtin_classify_type({x}) == 8 || __builtin_classify_type({x}) == 9"),
    ("struct or union value", "__builtin_classify_type({x}) == 12 || __builtin_classify_type({x}) == 13"),
    ("void expression", "__builtin_types_compatible_p(__typeof__({x}), void)"),
    ("not a constant", "sizeof(__typeof__({x}))"),
    ("initializer list", "sizeof((int[]) {x})"),
)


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


def leaves(structs, struct):
    """Every checked member of a struct as (path, type, value).

    A path is a list of field names (str) and array indexes (int).
    """
    out, k = [], 0

    def walk(path, t):
        nonlocal k
        if isinstance(t, Array):
            # Every element of a short array; the ends of a long one. Blood traps on a bool that is not 0 or 1.
            whole = t.count <= 8 or has_bool(structs, t.element)
            for i in range(t.count) if whole else (0, t.count - 1):
                walk([*path, i], t.element)
        elif isinstance(t, Record):
            for name, inner in structs[t.name].fields:
                walk([*path, name], inner)
        else:
            k = k % 100 + 1
            kind = getattr(t, "kind", "address")
            # A bool has room for one bit, so it gets the bits of k over several rounds.
            value = k if kind in ("bool", "f32", "f64") else fill(t.size, kind, k)
            out.append((path, t, value))

    for name, t in struct.fields:
        walk([name], t)
    return out


def c_literal(v: int) -> str:
    return f"{v}ull" if v >= 0 else f"({v + 1}ll - 1)"


def makers(header: str, structs) -> str:
    """probe.c: one function per struct that returns it with a distinct value in each member."""
    out = [f'#include "{header}"', "#include <string.h>"]
    for s in structs.values():
        sets = []
        for path, t, value in leaves(structs, s):
            literal = f"(({value} >> round) & 1)" if getattr(t, "kind", "") == "bool" else c_literal(value)
            member = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in path)
            # memcpy, because the member may be const.
            sets.append(
                f"  {{ __typeof__(s{member}) v = (__typeof__(s{member})){literal}; "
                f"memcpy((void *)&s{member}, &v, sizeof v); }}"
            )
        out.append(
            f"{s.c_name} {MAKER_PREFIX}{s.name}(int round) {{\n  {s.c_name} s; memset(&s, 0xAA, sizeof s);\n"
            + "\n".join(sets)
            + "\n  return s;\n}"
        )
    return "\n".join(out) + "\n"


def compile_c(source: str, *args: str) -> str:
    r = subprocess.run(["clang", "-w", *args, "-x", "c", "-", "-o", "-"], input=source, capture_output=True, text=True)
    if r.returncode:
        raise Failure(
            "clang could not compile the checks",
            "check that the header compiles on its own with clang",
            r.stderr.strip().splitlines()[-10:],
        )
    return r.stdout


def preprocess(source: str, cflags: list[str]) -> str:
    return compile_c(source, "-E", "-P", *cflags)


def declarations_ir(header: str, cflags: list[str], names: list[str], prototypes: str = "") -> str:
    """LLVM IR in which clang declares every function."""
    # A macro may have the name of the function: `#define SDL_memcpy memcpy`.
    undefine = "\n".join(f"#undef {n}" for n in names)
    table = ", ".join(f"(void *){n}" for n in names)
    source = f'#include "{header}"\n{prototypes}{undefine}\nvoid *bindgen_table[] = {{{table}}};\n'
    return compile_c(source, "-S", "-emit-llvm", "-O0", *cflags)
