"""Compare the constants of Blood files with the macros and enumerators of a C header."""

import math
import os
import pathlib
import re
import struct
import tempfile
from dataclasses import replace

from clang import cindex
from clang.cindex import CursorKind as K
from clang.cindex import TypeKind as T

from . import comments, probes, source
from .ctype import CHARS, INTS, innermost
from .header import Reader, balanced

SOURCES = (".c", ".cc", ".cpp", ".cxx", ".c++", ".m", ".mm")


def scoped(cursor, prefix: str = ""):
    """(qualified name, cursor) of each constant and enumerator that C++ has at namespace scope."""
    for c in cursor.get_children():
        kind = comments.kind(c)
        if kind == K.NAMESPACE:  # one without a name adds nothing to a qualified name
            named = c.spelling and not c.is_anonymous()
            yield from scoped(c, f"{prefix}::{c.spelling}" if named else prefix)
        elif kind in (K.LINKAGE_SPEC, K.UNEXPOSED_DECL):  # `extern "C"` is not a scope
            yield from scoped(c, prefix)
        elif kind == K.ENUM_DECL and not c.is_scoped_enum():
            yield from ((f"{prefix}::{e.spelling}", e) for e in c.get_children())
        elif kind == K.VAR_DECL and innermost(c.type)[0].is_const_qualified():
            if c.semantic_parent != c.lexical_parent:  # defines a member of a class or of another namespace
                continue
            yield f"{prefix}::{c.spelling}", c


# C++ has no `_Generic`, so templates name the kind: 0 is not a number. `constexpr` makes clang compute each value
# here. A macro of the header may be called `T` or `v`, hence the prefixes.
CPP = r"""
#undef static
#undef constexpr
#undef bool
template<int bindgen_n> struct bindgen_is { static const int bindgen_value = bindgen_n; };
template<class bindgen_p> struct bindgen_promoted : bindgen_is<0> {};
template<> struct bindgen_promoted<int> : bindgen_is<6> {};
template<> struct bindgen_promoted<unsigned> : bindgen_is<7> {};
template<> struct bindgen_promoted<long> : bindgen_is<8> {};
template<> struct bindgen_promoted<long long> : bindgen_is<8> {};
template<> struct bindgen_promoted<unsigned long> : bindgen_is<9> {};
template<> struct bindgen_promoted<unsigned long long> : bindgen_is<9> {};
template<> struct bindgen_promoted<float> : bindgen_is<10> {};
template<> struct bindgen_promoted<double> : bindgen_is<11> {};
// A class that converts to a number is not one.
template<class bindgen_t, class bindgen_p> struct bindgen_kind
    : bindgen_is<__is_class(bindgen_t) || __is_union(bindgen_t) ? 0 : bindgen_promoted<bindgen_p>::bindgen_value> {};
template<class bindgen_p> struct bindgen_kind<char, bindgen_p> : bindgen_is<(char)-1 < 0 ? 1 : 2> {};
template<class bindgen_p> struct bindgen_kind<signed char, bindgen_p> : bindgen_is<1> {};
template<class bindgen_p> struct bindgen_kind<unsigned char, bindgen_p> : bindgen_is<2> {};
template<class bindgen_p> struct bindgen_kind<short, bindgen_p> : bindgen_is<3> {};
template<class bindgen_p> struct bindgen_kind<unsigned short, bindgen_p> : bindgen_is<4> {};
template<class bindgen_p> struct bindgen_kind<bool, bindgen_p> : bindgen_is<5> {};
template<class bindgen_t> bindgen_t bindgen_decay(const bindgen_t &);
template<class bindgen_t> constexpr unsigned long long bindgen_bits(bindgen_t bindgen_x) {
    return (unsigned long long)bindgen_x; }
constexpr unsigned long long bindgen_bits(float bindgen_x) { return __builtin_bit_cast(unsigned, bindgen_x); }
constexpr unsigned long long bindgen_bits(double bindgen_x) {
    return __builtin_bit_cast(unsigned long long, bindgen_x); }
static void bindgen_one(bool) {}
#define BINDGEN_GLOBAL extern "C" __attribute__((used)) constexpr
#define BINDGEN_NUMBER(i, x) _Static_assert(sizeof((bindgen_one(x), 0)), ""); \
    BINDGEN_GLOBAL int bindgen_k##i = bindgen_kind<__decltype(bindgen_decay((x))), __decltype(+(x))>::bindgen_value; \
    _Static_assert(bindgen_k##i, ""); BINDGEN_GLOBAL unsigned long long bindgen_v##i = bindgen_bits(+(x));
#define BINDGEN_STRING(i, x) _Static_assert(sizeof(x), ""); BINDGEN_GLOBAL char bindgen_v##i[] = x;
"""


def compile_cpp(reader: Reader, exprs: list[str], macro: str, moved: bool = False) -> dict:
    """As `probes.compile_constants`, in the C++ of the file. What fails is left out."""
    head = f'#include "{reader.header}"\n{CPP}'
    epoch = "86401" if os.environ.get("SOURCE_DATE_EPOCH") == "0" else "0"
    env = {**os.environ, "SOURCE_DATE_EPOCH": epoch} if moved else None
    with tempfile.TemporaryDirectory() as tmp:
        unit = pathlib.Path(tmp, "constants.mm" if reader.language.startswith("objective") else "constants.cpp")
        lines_file = pathlib.Path(tmp, "elsewhere.h") if moved else unit
        first_line = 9000 if moved else head.count("\n") + 1

        def build(some):
            body = "".join(f"{macro}({i}, {x})\n" for i, x in enumerate(some))
            if moved:
                unit.write_text(head + 'enum { bindgen_moved = __COUNTER__ };\n#include "elsewhere.h"\n')
                lines_file.write_text("#line 9000\n" + body)
            else:
                unit.write_text(head + body)
            args = ["-ferror-limit=0", *reader.cflags, "-S", "-emit-llvm", "-O0", str(unit), "-o", "-"]
            return probes.clang(*args, env=env)

        # An error on no line of ours, as before C++11: nothing can be told.
        left, r = probes.drop_failing(exprs, build, str(lines_file), first_line, lambda some, _: some)
        if not left:
            return {}
        # Name the variables as `read_constants` knows those of C.
        ours = r"^@(bindgen_[kv]\d+) = (?:dso_local )?"
        ir = re.sub(ours, r"@bindgen_constants.\1 = internal ", r.stdout, flags=re.M)
        return probes.read_constants(ir, left, macro)


def evaluate_cpp(reader: Reader, exprs: list[str]) -> dict:
    """{expression: Constant} of those that are one number or string."""
    values = {}
    for macro in ("BINDGEN_NUMBER", "BINDGEN_STRING"):
        first = compile_cpp(reader, [x for x in exprs if x not in values], macro)
        again = compile_cpp(reader, list(first), macro, moved=True)  # `__LINE__` and friends are not constants
        values |= {x: c for x, c in first.items() if again.get(x) == c}
    return values


def cpp_names(reader: Reader, wanted: list, macros: dict):
    """(name -> cursor, name -> expression, name -> why not compared) for the constants of a C++ file."""
    declared: dict[str, dict] = {}
    for qualified, c in scoped(reader.tu.cursor):
        system = cindex.conf.lib.clang_Location_isInSystemHeader(c.location)
        if c.spelling in wanted and not (system and qualified.count("::") > 1):  # not the insides of `std`
            declared.setdefault(c.spelling, {})[qualified] = c
    test = "".join(f"#ifdef {n}\nbindgen_defined_{n}\n#endif\n" for n in macros)
    args = ["-E", "-P", *reader.cflags, "-x", reader.language, "-"]
    out = probes.clang(*args, source=f'#include "{reader.header}"\n{test}').stdout
    defined = set(re.findall(r"^bindgen_defined_(\S+)$", out, re.M))
    definitions = {c.spelling: c for c in reader.top if c.kind == K.MACRO_DEFINITION}
    brackets: dict = {}
    theirs, exprs, why = {}, {}, {}
    for name in wanted:
        macro, found = macros.get(name), declared.get(name, {})
        itself = macro and [t.spelling for t in macro.get_tokens()][1:] in ([name], ["(", name, ")"])
        if macro and not itself and (name in defined or not found):  # the macro replaces the name everywhere
            theirs[name] = macro
            if balanced(name, definitions, brackets):
                exprs[name] = name
            else:  # it would break the lines after it
                why[name] = "not a value"
        elif len(found) > 1:
            theirs[name], why[name] = macro, f"C++ has {' and '.join(sorted(found))}"
        elif found:
            ((qualified, c),) = found.items()
            theirs[name], exprs[name] = c, qualified
    return theirs, exprs, why


def same_value(ours: source.Constant, theirs) -> bool:
    value, other = ours.value, number(theirs)
    if theirs.kind == "string":
        return (value.encode(errors="surrogatepass") if isinstance(value, str) else value) == other
    if isinstance(value, float) and isinstance(other, float):  # bit by bit: 0.1 is not 0.1f
        return struct.pack("d", value) == struct.pack("d", other)
    # `#define ALL 0xFFFFFFFF` is -1 in an i32.
    return value == other or same_bits(ours, other) and bits(ours.type) == bits(theirs.kind)


def bits(scalar: str) -> int:
    """Of an integer type of Blood or of the header. The names without a number have 64."""
    number = re.fullmatch(r"[iu](\d+)", scalar)
    return int(number[1]) if number else 64


def same_bits(ours: source.Constant, other) -> bool:
    size = bits(ours.type)
    whole = isinstance(ours.value, int) and isinstance(other, int) and -(1 << size - 1) <= other < 1 << size
    return whole and (ours.value - other) % (1 << size) == 0


def close(ours: source.Constant, theirs) -> bool:
    """A float written with fewer digits or computed with another precision, or an integer in a smaller type."""
    value, other = ours.value, number(theirs)
    near = isinstance(value, float) and not isinstance(other, bytes) and math.isclose(value, other, rel_tol=1e-6)
    return near or same_bits(ours, other)


def number(c) -> int | float | bytes:
    """The value of a C constant, which has the bits of a float."""
    if c.kind not in ("f32", "f64"):
        return c.value
    size = "f" if c.kind == "f32" else "d"
    return struct.unpack(size, c.value.to_bytes(struct.calcsize(size), "little"))[0]


def constants(reader: Reader, ours: list[source.Constant]):
    """(constant, kind, more of its entry) of each that has the name of a macro or an enumerator."""
    wanted, theirs = dict.fromkeys(c.name for c in ours), {}  # in the order of the files, so that runs agree
    cpp = "++" in reader.language
    for c in reader.top:
        macro = c.kind == K.MACRO_DEFINITION and c.spelling in wanted and c.location.file
        if macro and not cindex.conf.lib.clang_Cursor_isMacroFunctionLike(c) and len(list(c.get_tokens())) > 1:
            theirs[c.spelling] = c
    if cpp:
        theirs, exprs, rejected = cpp_names(reader, wanted, theirs)
    else:
        for e in (e for c in reader.enums(reader.tu.cursor) for e in c.get_children()):
            if e.spelling in wanted:
                theirs.setdefault(e.spelling, e)
        for c in reader.top:
            if (
                c.kind == K.VAR_DECL
                and c.spelling in wanted
                and c.location.file
                and c.storage_class == cindex.StorageClass.STATIC
                and c.type.is_const_qualified()
                and c.type.get_canonical().kind in (*INTS, T.BOOL, T.FLOAT, T.DOUBLE, T.ENUM, *CHARS)
            ):
                theirs.setdefault(c.spelling, c)
    names = [n for n in wanted if n in theirs]
    if not names:
        return
    if cpp:
        got = evaluate_cpp(reader, list(dict.fromkeys(exprs.values())))
        found = [replace(got[x], name=n) for n, x in exprs.items() if x in got]
        rejected |= {n: "not a number or a string that C++ can compute" for n, x in exprs.items() if x not in got}
    else:
        cflags = [*reader.cflags, *(["-x", reader.language] if reader.language != "c" else [])]
        found, rejected = probes.evaluate_constants(reader.header, cflags, names)
    values = {c.name: c for c in found}
    header = pathlib.Path(reader.header)
    folder = header.parent.resolve()
    # A symlink to or from an include directory must not make its siblings local.
    local = header.parent.name != "include" and folder.name != "include"
    for c in ours:
        if c.name in rejected:
            yield c, "unchecked", {"why": rejected[c.name] if cpp else f"C: {rejected[c.name]}"}
        elif c.name in values and c.value is None:
            yield c, "unchecked", {"why": "the value in Blood is not a literal of its type"}
        elif c.name in values and not c.exact:
            yield c, "unchecked", {"why": "Blood has its own code for this function: the last bit may differ"}
        elif c.name in values:
            theirs_is, file = values[c.name], theirs[c.name].location.file.name
            if same_value(c, theirs_is):
                yield c, "correct", {}
                continue
            differ = f"Blood has {c.value!r}, C has {shown(theirs_is)}"
            # In a namespace of C++ it may be another constant than the one that Blood means.
            inside = cpp and exprs[c.name].count("::") > 1
            # A name such as `BUFSIZ` may come from any header that this one includes, and a macro `MAX` in a source
            # file is its own business. An enumerator of that file is not: a shim declares them for its callers.
            origin = pathlib.Path(file)
            same_folder = origin.parent.resolve() == folder
            same_file = same_folder and origin.name == header.name
            near = same_file or local and same_folder
            enumerator = theirs[c.name].kind == K.ENUM_CONSTANT_DECL and same_file
            shared = enumerator or header.suffix.lower() not in SOURCES
            sure = near and not inside and shared
            if sure and not close(c, theirs_is):
                yield c, "incorrect", {"differences": [differ]}
            else:
                where = f"{exprs[c.name][2:]} in {file}" if inside else f"in {file}"
                other = "almost the same" if close(c, theirs_is) else f"{where}: it may be another constant"
                yield c, "unchecked", {"why": f"{differ}, {other}"}


def shown(c) -> str:
    if c.kind in ("f32", "f64"):
        return repr(number(c))
    return repr(c.value.decode(errors="replace")) if c.kind == "string" else str(c.value)
