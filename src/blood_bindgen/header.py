"""Read a C header with libclang into the model."""

import contextlib
import ctypes
import fnmatch
import os
import re
import subprocess
from collections import Counter
from ctypes import c_char_p
from dataclasses import replace
from itertools import count, takewhile

from clang import cindex
from clang.cindex import CursorKind as K
from clang.cindex import TypeKind as T

from . import comments, names, probes, target, wrap
from .comments import kind
from .model import (
    Address,
    Array,
    Callback,
    Constant,
    CString,
    Failure,
    Function,
    Library,
    Member,
    Param,
    Pointer,
    Record,
    Scalar,
    Storage,
    Struct,
    Void,
    has_storage,
)

INTS = {
    T.SCHAR: "i8",
    T.CHAR_S: "i8",
    T.UCHAR: "u8",
    T.CHAR_U: "u8",
    T.SHORT: "i16",
    T.USHORT: "u16",
    T.INT: "i32",
    T.UINT: "u32",
    T.LONGLONG: "i64",
    T.ULONGLONG: "u64",
    T.LONG: "long",
    T.ULONG: "ulong",
    T.BOOL: "bool",
    T.FLOAT: "f32",
    T.DOUBLE: "f64",
}
FIXED = {"long": "i64", "ulong": "u64", "size_t": "u64", "ssize_t": "i64", "off_t": "i64"}
NAMED = {t: t for t in ("size_t", "ssize_t", "off_t")} | {t: "off_t" for t in ("__off_t", "__off64_t", "off64_t")}
CHARS = (T.CHAR_S, T.CHAR_U)  # plain `char`: signed, or unsigned as on arm64 Linux
FUNCTION_TYPES = (T.FUNCTIONPROTO, T.FUNCTIONNOPROTO)
ARRAY_TYPES = (T.CONSTANTARRAY, T.INCOMPLETEARRAY, T.VARIABLEARRAY)
# The pointer rules of the README. An integer with one of these names counts the pointer next to it.
COUNT = re.compile(
    r"(?i:^(n|sz|argc|nmemb|nfds|nr|rank|cap|max|nelems?)$|(count|cnt|len|length|size|capacity|bytes?|num)_*$|(^|_)(n|nb|num)(_|$)|(^|_)avail(able)?(_|$)"
    r"|^_*n_?[a-z]+s$|^max[a-z]*s$)|[a-z]Num$|^_*(n|num)[A-Z]"
)
BYTES = re.compile(r"(?i:size|capacity|bytes?)_*$")
PLURAL = re.compile(r"(?i:((?<![su])s|argv|envp|strv|iov|list|array)(_in|_out|_inout|_return)?_*$)")
FREES = re.compile(r"(?i:free(?!type|ze)|(?<!f)unmap|release|dallocx)")  # such a function wants its own buffers back
VA_LIST = re.compile(r"\b(__builtin_|__gnuc_)?va_list\b|\b__va_list_tag\b")
VA_LIST_STRUCTS = ("__va_list_tag", "__va_list")  # x86-64, arm64 Linux. On macOS it is a `char *`.


# A header may hold bytes that are not UTF-8, in a comment or a string, and reading such a token would raise.
cindex.c_interop_string.value = property(
    lambda s: None if (v := c_char_p.value.__get__(s)) is None else v.decode(errors="replace")
)
# libclang knows types that its Python bindings do not, such as _Float16 (32) and __bf16 (39): reading one would raise.
for number in range(32, 40):
    with contextlib.suppress(ValueError):  # the bindings have it
        T(number)


class Skip(Exception):
    pass


def same_file(a, b) -> bool:
    return bool(a.location.file and b and b.location.file) and a.location.file.name == b.location.file.name


def read_only(t) -> bool:
    """Whether a pointer or array parameter is const. The canonical type of `const S items[]` loses it."""
    c = t.get_canonical()
    if c.kind not in ARRAY_TYPES:
        return c.get_pointee().is_const_qualified()
    while t.kind in (T.ELABORATED, T.TYPEDEF) and not t.is_const_qualified():
        t = t.get_declaration().underlying_typedef_type
    return t.is_const_qualified() or t.kind in ARRAY_TYPES and t.element_type.get_canonical().is_const_qualified()


def c_convention(t) -> bool:
    """Whether a function type is called as C calls by default, the only way Blood knows: not `ms_abi` and the like."""
    convention = cindex.conf.lib.clang_getFunctionTypeCallingConv
    convention.argtypes, convention.restype = [cindex.Type], ctypes.c_int
    return convention(t) == 1  # CXCallingConv_C


def is_va_list(t) -> bool:
    """Also behind typedefs, pointers and arrays: on macOS only the spelling tells."""
    while not VA_LIST.search(t.spelling):
        d = t.get_declaration()
        if d.kind == K.TYPEDEF_DECL:
            t = d.underlying_typedef_type
        elif t.kind == T.POINTER:
            t = t.get_pointee()
        elif t.kind in ARRAY_TYPES:
            t = t.element_type
        elif t.kind == T.FUNCTIONPROTO:  # a callback that gets one
            return any(map(is_va_list, t.argument_types()))
        else:
            return False
    return True


def round_up(n: int, to: int) -> int:
    return -(-n // to) * to


def fixed(t):
    """Blood refuses a typed pointer to CLong, CSize or COff, or to a struct that has one."""
    return Scalar(FIXED[t.kind], t.size) if isinstance(t, Scalar) and t.kind in FIXED else t


def body(macro) -> list[str]:
    """The tokens after the name. libclang leaves a line continuation on the token that follows it."""
    return [t.spelling.replace("\\\n", "").strip() for t in macro.get_tokens()][1:]


def balanced(name: str, definitions: dict, known: dict) -> bool:
    """Whether every bracket in the expansion of a macro is closed. `known` caches what each macro leaves open."""
    stack = [name]  # not recursion: a header may define thousands of macros, each from the one before
    while stack:
        current = stack[-1]
        macro = definitions.get(current)
        function_like = macro and cindex.conf.lib.clang_Cursor_isMacroFunctionLike(macro)
        tokens = [] if not macro or function_like else body(macro)
        if current not in known:
            known[current] = ""  # a macro does not expand inside itself
            stack += [t for t in tokens if t in definitions and t not in known]
            continue
        stack.pop()
        left, before = "".join(t if t in tuple("()[]{}") else known.get(t, "") for t in tokens), None
        while left != before:
            left, before = re.sub(r"\(\)|\[\]|\{\}", "", left), left
        known[current] = left
    return not known[name]


class Reader:
    def __init__(
        self,
        header: str,
        allow: list[str],
        include: list[str],
        define: list[str],
        before: list[str],
        package: str | None = None,
        pointers: list[str] = (),
        arrays: list[str] = (),
    ):
        if not os.path.isfile(header):
            raise Failure(
                "header not found", "pass the path of an existing C header, such as /usr/include/zlib.h", [header]
            )
        # Absolute, because the C probes are compiled from other folders.
        self.header = os.path.abspath(header)
        # Both go inside `#include "..."`, where a quote would end the name and include another file.
        if bad := [p for p in (self.header, *before) if re.search(r'["\r\n]', p)]:
            raise Failure("unusable header path", "rename it: no quotes or line breaks", [repr(p) for p in bad])
        self.allow = allow
        self.package = package  # set by --wrap
        # `function.parameter` globs, from --pointer and --array.
        self.overrides = [(x, how) for how, globs in (("array", arrays), ("pointer", pointers)) for x in globs]
        self.matched: set[str] = set()
        self.written: set[str] = set()  # USRs of structs that some function can write to
        self.include = [os.path.abspath(p) for p in include]
        self.cflags = [f"-I{p}" for p in self.include] + [f"-D{d}" for d in define]
        for h in before:
            self.cflags += ["-include", h]
        self.lib = Library()
        self.tu = self.parse()
        self.typedefs: dict[str, str] = {}  # struct USR -> typedef name
        self.aliased: dict[str, str] = {}  # typedef name of a struct -> its USR
        self.lent: set[str] = set()  # USRs of structs that C hands out by pointer
        self.symbols: dict[str, str] = {}  # function -> linker symbol, which a redeclaration may change
        self.anonymous: dict[int, str] = {}  # hash of a record without a name -> the name given to it
        self.fields: dict[int, tuple] = {}  # hash of a C field -> the doc key of where it ended up
        self.taken: set[str] = set()  # names that C declares, which a given name must avoid
        self.linked: set[str] = set()  # names and symbols of every function and variable
        self.macros: set[str] = set()
        self.named: dict[tuple, str] = {}  # (is a typedef, C name) of a record -> its name in Blood
        self.records: dict[str, str] = {}  # record USR -> the same, for its comments
        self.aliases: set[str] = set()  # every typedef name
        self.globals: dict[str, str] = {}  # wrapper symbol of a getter or setter -> variable
        self.scan()

    def parse(self):
        try:
            resources = subprocess.run(
                ["clang", "-print-resource-dir"], capture_output=True, text=True, check=True, timeout=probes.TIMEOUT
            ).stdout.strip()
            flags = target.libclang_args()
        except (OSError, subprocess.CalledProcessError) as e:
            raise Failure(
                "clang is not available",
                "install clang and put it on PATH; on macOS, run xcode-select --install",
                [str(e)],
            ) from e
        # Included, not parsed as the main file: `#pragma once` and __INCLUDE_LEVEL__ guards need that.
        main = "blood_bindgen_main.c"
        tu = cindex.Index.create().parse(
            main,
            unsaved_files=[(main, f'#include "{self.header}"\n')],
            # The pip libclang may be older than clang and fail on its intrinsics, which no library API needs.
            args=["-x", "c", *flags, "-D__IMMINTRIN_H", "-isystem", resources + "/include", *self.cflags],
            options=cindex.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD,
        )
        bad = [str(d) for d in tu.diagnostics if d.severity >= 3]
        if bad:
            text = "\n".join(bad)
            if "file not found" in text:
                fix = "pass the missing folders with -I"
            elif "unknown type name" in text:
                fix = "include the header that declares the type first, for example --include stdio.h"
            elif "included directly" in text:
                fix = "bind a header that only has the #include that the message names, with --allow 'prefix*'"
            else:
                fix = "define the macros that the header expects with -D"
            raise Failure("clang could not parse the header", fix, bad[:5])
        return tu

    def allowed(self, c) -> bool:
        """Without --allow: only what the header itself declares, not what it includes."""
        if self.allow:
            return any(fnmatch.fnmatchcase(c.spelling, p) for p in self.allow)
        return c.location.file is not None and c.location.file.name == self.header

    def declared(self, cursor):
        """Every global name, including the tags and constants declared inside records."""
        for c in cursor.get_children():
            yield c.spelling
            if kind(c) in (K.STRUCT_DECL, K.UNION_DECL, K.ENUM_DECL):
                yield from self.declared(c)

    def scan(self):
        self.taken.update(self.declared(self.tu.cursor))
        heads = Counter()  # struct USR -> how many structs start with it
        for c in self.tu.cursor.get_children():
            if c.kind in (K.FUNCTION_DECL, K.VAR_DECL):
                self.linked.update((c.spelling, target.symbol(c.mangled_name) or c.spelling))
            elif c.kind == K.MACRO_DEFINITION:
                self.macros.add(c.spelling)
            if c.kind == K.TYPEDEF_DECL:
                self.aliases.add(c.spelling)
                t = c.underlying_typedef_type.get_canonical()
                if t.kind == T.RECORD and not t.is_const_qualified():
                    self.aliased[c.spelling] = usr = t.get_declaration().get_usr()
                    self.typedefs.setdefault(usr, c.spelling)
            elif c.kind == K.STRUCT_DECL and c.is_definition() and (first := next(iter(c.type.get_fields()), None)):
                t = first.type.get_canonical()
                if t.kind == T.RECORD:
                    heads[t.get_declaration().get_usr()] += 1
            elif c.kind == K.FUNCTION_DECL:
                allowed = self.allowed(c)
                if allowed:
                    self.symbols[c.spelling] = target.symbol(c.mangled_name)
                args = [a.type.get_canonical() for a in c.get_arguments()]
                for t in (a.type for a in c.get_arguments()):
                    k = t.get_canonical()
                    with contextlib.suppress(ValueError):  # a type that this libclang does not know: `_Float16`
                        if k.kind in (T.POINTER, *ARRAY_TYPES) and not read_only(t):
                            p = k.element_type if k.kind in ARRAY_TYPES else k.get_pointee()
                            self.written.add(p.get_declaration().get_usr())
                # `S *new()` or `int open(S **out)`: S belongs to C, so a copy of it must never go back.
                self.lend([c.result_type.get_canonical(), *(t.get_pointee() for t in args)], c, allowed)
            elif c.kind == K.VAR_DECL and self.package and self.allowed(c):
                t = c.type.get_canonical()
                while t.kind == T.POINTER or t.kind in ARRAY_TYPES:
                    self.lend([t], c, True)
                    t = (t.get_pointee() if t.kind == T.POINTER else t.element_type).get_canonical()
        # A base type, like `spa_pod`: a copy would lose the rest of the longer struct.
        self.lent.update(usr for usr, n in heads.items() if n > 2)

    def lend(self, types, by, allowed: bool):
        for t in types:
            p, deep = t.get_pointee(), False
            while p.kind == T.POINTER:  # also `const S **all(void)`, an array of C's own
                p, deep = p.get_pointee().get_canonical(), True
            if t.kind == T.POINTER and p.kind == T.RECORD and (deep or not p.is_const_qualified()):
                d = p.get_declaration()
                # A constructor that is not bound still counts if it is next to the struct,
                # unlike `S *init(S *s)` or `S *copy(const S *s)`.
                taken = (a.type.get_canonical().get_pointee().get_declaration() for a in by.get_arguments())
                if allowed or (same_file(by, d.get_definition()) and d.get_usr() not in (x.get_usr() for x in taken)):
                    self.lent.add(d.get_usr())

    # Types

    def scalar(self, t) -> Scalar | None:
        while t.kind in (T.ELABORATED, T.TYPEDEF):
            d = t.get_declaration()
            if d.kind != K.TYPEDEF_DECL:
                break
            if d.spelling in NAMED:
                return Scalar(NAMED[d.spelling], t.get_canonical().get_size())
            t = d.underlying_typedef_type
        c = t.get_canonical()
        if c.kind == T.ENUM:
            kind = INTS.get(c.get_declaration().enum_type.get_canonical().kind)
            return fixed(Scalar(kind, c.get_size())) if kind else None
        return Scalar(INTS[c.kind], c.get_size()) if c.kind in INTS else None

    def record(self, t, path: tuple[str, str] | None = None, made: list[str] | None = None) -> str:
        """Name of a struct or union; reads it the first time.

        `path` is (parent, field) for the type of a field, which names a record that has no name.
        Names given inside the record are added to `made`.
        """
        d = t.get_canonical().get_declaration()
        if d.spelling in VA_LIST_STRUCTS:
            raise Skip("va_list")
        lib = self.lib
        typedef = self.typedefs.get(d.get_usr())
        name = c_name = typedef or d.spelling
        anonymous = not re.fullmatch(r"\w+", name)
        if anonymous:
            if d.hash in self.anonymous:  # not the USR: two unions in the same struct may share it
                return self.anonymous[d.hash]
            if not path:
                raise Skip("anonymous struct")
            name = "_".join(path)
            name = self.type_name(name, name in self.taken)
        else:
            # Not by USR: a `struct S` first seen in a prototype has its own, and is bound as one type.
            if (key := (bool(typedef), name)) not in self.named:
                # `struct Foo` yields to a `typedef struct Bar Foo`, which C code writes without `struct`.
                usr = d.get_usr()
                self.named[key] = self.type_name(name, not typedef and self.aliased.get(name, usr) != usr)
            name = self.records[d.get_usr()] = self.named[key]
            if name in lib.structs or name in lib.opaque:
                return name
        full = d.get_definition()
        if full is None:
            lib.opaque[name] = True
            return name
        union, inner = full.kind == K.UNION_DECL, []
        if anonymous:  # before its fields, which may want the same name
            self.anonymous[d.hash] = name
        try:
            fields, members, unnamed = self.layout(full.type, name, union, inner)
            if not typedef:
                c_name = f"{'union' if union else 'struct'} {c_name}"
            lib.structs[name] = Struct(
                name,
                None if anonymous else c_name,
                full.type.get_size(),
                full.type.get_align(),
                fields,
                members,
                union,
                unnamed,
            )
        except Skip as e:
            # Nothing would check the types named inside a record that is left out.
            for child in inner:
                del lib.structs[child]
            self.anonymous = {k: v for k, v in self.anonymous.items() if v not in inner}
            if anonymous:  # the record that holds it reports why
                del self.anonymous[d.hash]
                raise
            lib.opaque[name] = True
            kind = "union" if union else "struct"
            lib.skipped.append(
                {"name": c_name or name, "kind": kind, "why": str(e), "effect": "opaque, usable only behind a pointer"}
            )
            return name
        if anonymous:
            made += [*inner, name]  # `made` exists, because a name needs a path
        return name

    def type_name(self, wanted: str, yields: bool) -> str:
        # `wanted` may be in no declaration that was seen: a tag of a parameter list, or `outer_field`.
        used = names.reserved([wanted]) | {"Self", *self.named.values(), *self.anonymous.values()}
        if yields:
            used.add(wanted)
        return names.unique([wanted], used, self.taken)[0]

    def members(self, t, union: bool, start: int = 0, end: int = 0):
        """The members of a record as (cursor, offset in bits, whether it stays an unnamed member).

        Blood has no anonymous members. Those of one in the same kind of record join its parent, as in C,
        unless that would move them: a struct with tail padding, or one that is not where its fields would be.
        `end` is where the previous field ends, in bytes.
        """
        out = []
        for f in t.get_fields():
            if f.is_bitfield():
                if union:
                    raise Skip(f"bit-field {f.spelling} in a union".replace("  ", " "))
                offset = start + f.get_field_offsetof()
                out.append((f, offset, False))
                end = -(-(offset + f.get_bitfield_width()) // 8)
                continue
            record = f.type.get_canonical()
            d, offset = record.get_declaration(), start + f.get_field_offsetof()
            unnamed = record.kind == T.RECORD and bool(cindex.conf.lib.clang_Cursor_isAnonymousRecordDecl(d))
            if unnamed and d.kind == (K.UNION_DECL if union else K.STRUCT_DECL):
                inner = self.members(record, union, offset, end)
                if union or self.joins(inner, end, offset // 8 + record.get_size()):
                    out += inner
                    end = 0 if union else offset // 8 + record.get_size()
                    continue
            out.append((f, offset, unnamed))
            end = 0 if union else offset // 8 + f.type.get_size()
        return out

    def joins(self, members, end: int, stop: int) -> bool:
        """Whether the members would stay in place if they followed `end` directly."""
        for f, offset, _ in members:
            if f.is_bitfield():
                return False
            end = round_up(end, f.type.get_align())
            if offset != 8 * end:
                return False
            end += f.type.get_size()
        return end == stop

    def layout(self, t, name: str, union: bool, made: list[str]):
        """The fields of the Blood struct, the C members that need accessors, and which fields have no name in C."""
        named, unnamed = [], set()
        members = self.members(t, union)
        used = {f.spelling for f, _, anonymous in members if not anonymous}
        for f, offset, anonymous in members:
            field = f.spelling
            if anonymous:
                field = next(x for n in count() if (x := f"anon{n}") not in used)
                used.add(field)
                unnamed.add(field)
            value = None if f.is_bitfield() else self.value(f.type, True, (name, field), made)
            named.append((f, field, offset, value))
            self.fields[f.hash] = ("field", name, field)
        if union:
            return self.union_fields(t, named), [], frozenset(unnamed)
        fields, accessors = self.struct_fields(t, named)
        return fields, accessors, frozenset(unnamed)

    def union_fields(self, t, named):
        fields = [(field, value) for _, field, _, value in named]
        if not fields:
            raise Skip("empty union")
        size, widest = max(f.type.get_size() for f, *_ in named), max(self.alignment(x) for _, x in fields)
        if (t.get_size(), t.get_align()) != (round_up(size, widest), widest):
            raise Skip("packed or aligned union")
        by_value = not any(has_storage(self.lib.structs, x) for _, x in fields)
        if by_value and not target.arm() and t.get_size() <= 16 and self.drops_bytes([x for _, x in fields]):
            raise Skip("clang loses bytes of this union when it is passed by value")
        return fields

    def struct_fields(self, t, named):
        size, align = t.get_size(), t.get_align()
        plain, others, end, widest = [], [], 0, 1  # plain and others: (offset in bytes or bits, ...)
        bitfields = packed = shifted = False
        for f, field, offset, value in named:
            # What Blood aligns to, which `aligned` on a typedef can make differ from C.
            natural = f.type.get_align() if f.is_bitfield() else self.alignment(value)
            if f.is_bitfield():
                bitfields = True
                if not f.spelling:  # only padding, but on arm64 Linux its type aligns the struct
                    widest = max(widest, min(natural, align))
                    continue
                scalar = self.scalar(f.type)
                if not scalar:
                    raise Skip(f"type {f.type.spelling}")
                if f.type.get_canonical().is_const_qualified():
                    raise Skip(f"const bit-field {f.spelling}")
                others.append((f.spelling, fixed(scalar), offset, f.get_bitfield_width()))
            else:
                # clang passes a struct by value in memory if a field is off the alignment of its C type.
                aligned = offset % (8 * max(natural, f.type.get_align())) == 0
                packed |= not aligned
                shifted |= offset != 8 * round_up(end, natural)
                end = offset // 8 + f.type.get_size()
                if aligned and natural <= align:
                    plain.append((offset // 8, field, value, f.type.get_size(), natural))
                else:
                    others.append(self.unaligned(f, value, offset))
            widest = max(widest, natural)
        if not plain and not others:
            raise Skip("empty struct")
        # An aligned attribute stays out. A packed struct, or one with bit-fields, is laid out below.
        packed |= align < widest
        natural_layout = not shifted and (size, align) == (round_up(end, widest), widest)
        if align > min(widest, 8) or not (bitfields or packed or natural_layout):
            raise Skip("packed or aligned struct")
        unit = 1
        if align > max([1, *(x[4] for x in plain)]):
            # Only a bit-field asks for this alignment, so the whole struct is one array of that unit.
            whole = {x[1] for x in plain}
            others += [self.unaligned(f, value, offset) for f, field, offset, value in named if field in whole]
            plain, unit = [], align
        fields, members, cursor = [], [], 0
        used = {x[1] for x in plain}
        getters = [n for n, *_ in others]
        setters = dict(zip(getters, names.unique([f"set_{n}" for n in getters], set(getters)), strict=True))
        for offset, field, value, width, natural in [*plain, (size, None, None, 0, align)]:
            inside = [m for m in others if 8 * cursor <= m[2] < 8 * offset]
            if inside or offset != round_up(cursor, natural):
                storage = names.unique([f"bits{cursor}_"], used)[0]
                fields.append((storage, Storage((offset - cursor) // unit, unit)))
                members += [Member(n, v, storage, at - 8 * cursor, w, setters[n]) for n, v, at, w in inside]
            if field is not None:
                fields.append((field, value))
            cursor = offset + width
        return fields, members

    def unaligned(self, f, value, offset: int):
        """A member that gets accessors: (name, type, offset in bits, bits of one value)."""
        element = value.element if isinstance(value, Array) else value
        if not isinstance(element, (Scalar, Address)):
            raise Skip(f"unaligned member {f.spelling}")
        c = f.type.get_canonical()  # sees the const of a typedef, and of the elements of an array
        if c.is_const_qualified():
            raise Skip(f"const unaligned member {f.spelling}")
        width = c.element_type.get_size() if isinstance(value, Array) else c.get_size()
        return f.spelling, value, offset, 8 * width

    def drops_bytes(self, members: list) -> bool:
        """clang passes eight bytes of floats as one `float` if the member that it goes by has padding after it."""
        used = [dict(self.data(t, 0)) for t in members]  # byte offset -> is a float
        for start in (0, 8):
            floats = all(u.get(i, True) for u in used for i in range(start, start + 8))
            high = start + 4
            holes = any(self.size(t) > high and high not in u for t, u in zip(members, used, strict=True))
            if floats and holes and any(high in u for u in used):
                return True
        return False

    def size(self, t) -> int:
        if isinstance(t, Array):
            return t.count * self.size(t.element)
        return self.lib.structs[t.name].size if isinstance(t, Record) else t.size

    def data(self, t, at: int):
        """(offset, is a float) for every byte under 16 that holds a value, not padding."""
        if at >= 16:
            return
        if isinstance(t, Array):
            step = self.size(t.element)
            for i in range(min(t.count, 16)):
                yield from self.data(t.element, at + i * step)
        elif isinstance(t, Record):
            s, end = self.lib.structs[t.name], 0
            for _, inner in s.fields:
                align = self.alignment(inner)
                offset = 0 if s.union else round_up(end, align)
                end = offset + self.size(inner)
                yield from self.data(inner, at + offset)
        else:
            for i in range(t.size):
                yield at + i, getattr(t, "kind", "") in ("f32", "f64")

    def alignment(self, t) -> int:
        if isinstance(t, Array):
            return self.alignment(t.element)
        return self.lib.structs[t.name].align if isinstance(t, Record) else t.size

    def pointee(self, p):
        c = p.get_canonical()
        if c.kind == T.VOID or c.kind in FUNCTION_TYPES:
            return Void()
        if c.kind == T.RECORD:
            try:
                name = self.record(p)
            except Skip as e:
                if str(e) == "va_list":
                    raise
                return Void()
            return Record(name)
        if c.kind == T.POINTER:
            return self.pointer(c)
        scalar = self.scalar(p)
        if not scalar:
            raise Skip(f"type {p.spelling}")
        return scalar

    def pointer(self, t) -> Pointer:
        p = t.get_canonical().get_pointee()
        const = p.is_const_qualified()
        return Pointer(const, fixed(self.pointee(t.get_pointee() if t.kind == T.POINTER else p)))

    def value(self, t, in_struct: bool = False, path=None, made=None):
        c = t.get_canonical()
        if c.kind == T.CONSTANTARRAY:
            if not c.element_count:
                raise Skip("zero-length array")
            return Array(self.value(c.element_type, in_struct, path, made), c.element_count)
        if c.kind == T.POINTER:
            return Address() if in_struct else self.pointer(t)
        if c.kind == T.RECORD:
            name = self.record(t, path, made)
            if name not in self.lib.structs:
                raise Skip(f"by-value field of unsupported type {t.spelling}")
            if not in_struct and has_storage(self.lib.structs, Record(name)):
                raise Skip("by-value struct with bit-fields or packed members")
            return Record(name)
        scalar = self.scalar(t)
        if not scalar:
            raise Skip(f"type {t.spelling}")
        return fixed(scalar) if in_struct else scalar

    def callback(self, p) -> Callback:
        f = p.get_canonical()
        if f.kind != T.FUNCTIONPROTO or f.is_function_variadic():
            raise Skip("callback without a fixed prototype")
        if not c_convention(f):
            raise Skip("calling convention")
        args = tuple(self.argument(x) for x in f.argument_types())
        r = f.get_result()
        return Callback(args, None if r.get_canonical().kind == T.VOID else self.nested(r))

    def argument(self, t):
        """What a callback gets may stay an untyped pointer: a variadic callback, say."""
        if is_va_list(t):
            raise Skip("va_list")
        try:
            return self.nested(t)
        except Skip:
            return self.value(t)

    def nested(self, t):
        """A parameter or result of a callback, which may be a callback too."""
        p = t.get_canonical().get_pointee()
        return self.callback(p) if p.kind in FUNCTION_TYPES else self.value(t)

    def params(self, function) -> list[Param]:
        arguments = list(function.get_arguments())
        given = names.parameters([a.spelling for a in arguments])
        counts = [self.count(a) for a in arguments]
        name, result = function.spelling, function.result_type.get_canonical()
        ends, types = ["", *counts, ""], [a.type.get_canonical() for a in arguments]
        # `const S *a, const S *b, int n`: one count for a run of pointers to the same struct or pointer.
        pointees = [t.get_pointee() for t in types]
        kinds = (T.RECORD, T.POINTER)
        runs = [p.spelling.removeprefix("const ") if p.kind in kinds else str(i) for i, p in enumerate(pointees)]
        params = []
        for i, a in enumerate(arguments):
            p, same = pointees[i], runs[i].__eq__
            before = ends[i + 1 - len([*takewhile(same, runs[i::-1])])]
            after = ends[i + 1 + len([*takewhile(same, runs[i:])])]
            # The count before a `void *` may be that of the pointer before it, and before a `T **` that of a buffer.
            earlier = pointees[i - 2].kind if i > 1 else T.INVALID
            buffer = {after, "" if i > 1 and types[i - 2].kind == T.POINTER else before} & {"value", "bytes"}
            elements = "value" in (after, "" if earlier in (T.VOID, *INTS) else before)
            key = f"{name}.{given[i]}"
            pointer = types[i].kind in (T.POINTER, *ARRAY_TYPES) and p.kind not in FUNCTION_TYPES
            hits = [(x, how) for x, how in self.overrides if pointer and fnmatch.fnmatchcase(key, x)]
            frees = FREES.search(name) and pointer and not p.is_const_qualified() and p.kind != T.RECORD
            how = hits[-1][1] if hits else "pointer" if frees else None
            # One callback slot can be lent if nothing in the function may say that there are more.
            slot = p.kind == T.POINTER and p.get_pointee().kind in FUNCTION_TYPES
            near = set(counts if slot else (before, after)) - {""}
            param = self.param(a.spelling, a.type, near, bool(buffer), elements, result, how)
            lends = "slice" in param.how or "bytes" in param.how
            if hits and not (lends if how == "array" else param.how == "nullable"):
                raise Failure("--pointer or --array cannot apply here", "fix the pattern", [key])
            self.matched.update(x for x, _ in hits)
            params.append(param)
        return [replace(p, name=n) for p, n in zip(params, given, strict=True)]

    def count(self, a) -> str:
        """Whether the parameter may be the length of an array: "value", "bytes", "pointer", "unnamed" or ""."""
        t = a.type.get_canonical()
        how, t = ("pointer", t.get_pointee().get_canonical()) if t.kind == T.POINTER else ("value", t)
        if INTS.get(t.kind) in (None, "bool", "f32", "f64") or (a.spelling and not COUNT.search(a.spelling)):
            return ""
        return how if how == "pointer" else "bytes" if BYTES.search(a.spelling) else how if a.spelling else "unnamed"

    def holds_pointer(self, t) -> bool:
        t = t.get_canonical()
        if t.kind in ARRAY_TYPES:
            return self.holds_pointer(t.element_type)
        return t.kind == T.POINTER or any(self.holds_pointer(f.type) for f in t.get_fields())

    def lendable(self, p, const: bool) -> bool:
        """Whether Blood may pass the address of its own copy of this struct."""
        usr = p.get_declaration().get_usr()
        fields = [f.type.get_canonical().get_pointee().kind for f in p.get_fields()]
        # C remembers a table of functions, as `sqlite3_create_module` does.
        if usr in self.lent or const and 2 * sum(k in FUNCTION_TYPES for k in fields) > len(fields):
            return False
        # C may remember a struct that it writes and that holds pointers. Its readers get the same pointer.
        return not ((not const or usr in self.written) and self.holds_pointer(p))

    def param(self, name: str, t, near: set, buffer: bool, elements: bool, result, how: str | None) -> Param:
        """`near`: the counts next to it. `buffer`: one gives the length of a `void *`. `elements`: one counts the
        pointers of a `T **`. `how`: what the user wants."""
        c = t.get_canonical()
        if is_va_list(t):
            raise Skip("va_list")
        if c.kind in FUNCTION_TYPES:  # `int f(int g(int))` is a pointer too
            return Param(name, "value", self.callback(c))
        if c.kind in ARRAY_TYPES:
            p = c.element_type
        elif c.kind == T.POINTER:
            p = c.get_pointee()
        else:
            return Param(name, "move" if c.kind == T.RECORD else "value", self.value(t))
        const = read_only(t)
        p = p.get_canonical()
        if c.kind in ARRAY_TYPES and p.kind not in (*INTS, T.RECORD, T.POINTER):
            raise Skip("array parameter")
        if p.kind in FUNCTION_TYPES:
            return Param(name, "value", self.callback(p))
        # Not the canonical pointee, which would turn size_t into unsigned long.
        element = c.element_type if c.kind in ARRAY_TYPES else t.get_pointee() if t.kind == T.POINTER else p
        raw = Param(name, "nullable", Pointer(const, fixed(self.pointee(element))))
        counted = bool(near - {"pointer"})
        if how == "pointer":
            return raw
        if p.kind == T.POINTER:
            if p.get_pointee().kind in FUNCTION_TYPES:
                if not self.package or const or near or not name or PLURAL.search(name):
                    raise Skip("pointer to a function pointer")
                return Param(name, "out_callback", self.callback(p.get_pointee()))
            # `T **` is one pointer that C writes, unless it looks like an array.
            if const or elements or "pointer" in near or not name or PLURAL.search(name) or c.kind in ARRAY_TYPES:
                return raw
            return Param(name, "out", self.pointer(p))
        if p.kind == T.VOID:
            if const and c.kind == T.POINTER:
                return Param(name, "bytes")
            # `void *realloc(void *p, size_t size)`: what comes back may be the pointer that went in.
            lend = how == "array" or (buffer and result.kind != T.POINTER)
            return Param(name, "mut_bytes") if lend else raw
        if p.kind == T.RECORD:
            target = self.pointee(element)
            if not (isinstance(target, Record) and target.name in self.lib.structs):
                return raw
            if not how and not self.lendable(p, const):
                return raw
            # A slice also holds one struct, so it is the safe guess.
            if how or counted or c.kind in ARRAY_TYPES or PLURAL.search(name):
                return Param(name, "slice" if const else "mut_slice", target)
            # With a count behind a pointer, C may want NULL first. A result may point into the struct.
            if near or self.holds_pointer(result):
                return raw
            return Param(name, "nullable" if const else "out", target)
        if const and p.kind in CHARS:  # text, or bytes: `char tag[4]`, or what the user asked for
            return Param(name, "bytes") if how or c.kind == T.CONSTANTARRAY else Param(name, "nullable", CString())
        return Param(name, "slice" if const else "mut_slice", self.pointee(element))

    def result(self, t):
        c = t.get_canonical()
        if c.kind == T.VOID:
            return None
        if c.kind != T.POINTER:
            return self.value(t)
        p = c.get_pointee()
        if p.kind in FUNCTION_TYPES:
            if not self.package:
                raise Skip("returns a function pointer")
            return self.callback(p)
        return CString() if p.is_const_qualified() and p.kind in CHARS else self.pointer(c)

    # Walk

    def enums(self, cursor):
        """Also the enums declared inside structs, which are global in C."""
        for c in cursor.get_children():
            if kind(c) == K.ENUM_DECL and c.is_definition():
                yield c
            elif kind(c) in (K.STRUCT_DECL, K.UNION_DECL):
                yield from self.enums(c)

    def constants(self, macros: dict, seen: set):
        """Enum constants, and the object-like macros that are still defined after the header."""
        definitions = {c.spelling: c for c in self.tu.cursor.get_children() if c.kind == K.MACRO_DEFINITION}
        enumerators = [
            (e, c.enum_type)
            for c in self.enums(self.tu.cursor)
            for e in c.get_children()
            if kind(e) == K.ENUM_CONSTANT_DECL and self.allowed(e)
        ]
        names = [*macros, *(e.spelling for e, _ in enumerators)]
        defined = probes.defined(self.header, self.cflags, list(dict.fromkeys(names)))
        function_like = cindex.conf.lib.clang_Cursor_isMacroFunctionLike
        for e, t in enumerators:
            name, macro = e.spelling, definitions.get(e.spelling)
            itself = ([name], ["(", name, ")"])
            if name in defined and macro and not function_like(macro) and body(macro) not in itself:
                macros[name] = macro  # C code gets the macro, not the enum constant
                continue
            width = INTS.get(t.get_canonical().kind)
            if not width:
                self.skip(name, "enum", Skip(f"type {t.spelling}"))
                continue
            # libclang reads the sign from the type as written, which a typedef hides.
            bits = 1 if width == "bool" else 8 * t.get_canonical().get_size()
            value = e.enum_value % (1 << bits)
            if width.startswith(("i", "long")) and value >> (bits - 1):
                value -= 1 << bits
            self.lib.constants.append(Constant(name, FIXED.get(width, width), value))
        known = {c.name for c in self.lib.constants}
        values, brackets = [], {}
        for name, macro in macros.items():
            if name not in defined or name in known or name in seen:  # a macro may shadow a real function
                continue
            if function_like(macro):
                self.skip(name, "macro", Skip("function-like macro"))
            elif len(list(macro.get_tokens())) == 1:
                continue
            elif not balanced(name, definitions, brackets):
                self.skip(name, "macro", Skip("not a value"))  # it would break the lines after it in C
            else:
                values.append(name)
        constants, rejected = probes.evaluate_constants(self.header, self.cflags, values)
        for name, why in rejected.items():
            self.skip(name, "macro", Skip(why))
        self.lib.constants += constants

    def variable(self, c):
        """A function that reads a global variable, and one that writes it unless it is const."""
        t = c.type.get_canonical()
        try:
            if t.kind in ARRAY_TYPES:
                raise Skip("array variable")
            value = self.result(c.type)
            # Every C file has its own copy of a static one, and an address in it may be of that copy.
            fixed_value = t.is_const_qualified() and (isinstance(value, CString) or not self.holds_pointer(t))
            if c.storage_class == cindex.StorageClass.STATIC and not fixed_value:
                raise Skip("static variable")
            getter = wrap.getter(self.package, c, value)
            self.globals[getter.symbol] = c.spelling
            self.lib.functions.append(getter)
        except Skip as e:
            self.skip(c.spelling, "variable", e)
            return
        if t.is_const_qualified():
            return
        name = f"set_{c.spelling}"
        try:
            # Any function or variable of C, so that `set_x` never means something else than in C.
            if name in self.linked or name in self.macros:
                raise ValueError("the name is taken")
            setter = wrap.setter(self.package, c, value, self.taken)
            self.globals[setter.symbol] = c.spelling
            self.lib.functions.append(setter)
        except ValueError as e:
            self.skip(name, "variable", e)

    def compile_wrappers(self):
        """Leave out the wrappers that would not mean what the header says."""
        wrapped = [f for f in self.lib.functions if f.body]
        if not wrapped:
            return
        if defined := wrap.defined(self.header, self.cflags):
            self.drop(wrapped, f"the header defines {defined[0]}, which wrappers.c would define again")
            return
        taken = self.taken | self.linked
        self.drop([f for f in wrapped if f.symbol in taken], "the wrapper symbol is taken")
        names = {f.symbol: self.globals.get(f.symbol, f.name) for f in self.lib.functions if f.body}
        types = {f.symbol: self.aliases & set(re.findall(r"\w+", f.prototype)) for f in self.lib.functions if f.body}
        replaced = wrap.replaced(self.header, self.cflags, sorted({*names.values(), *set().union(*types.values())}))
        gone = [f for f in self.lib.functions if f.body and ({names[f.symbol]} | types[f.symbol]) & replaced]
        self.drop(gone, "a macro replaces the name")
        self.drop(wrap.rejected(self.header, self.cflags, self.lib.functions), "C cannot compile the wrapper")

    def drop(self, functions: list[Function], why: str):
        for f in functions:
            self.lib.functions.remove(f)
            self.skip(f.name, "variable" if f.symbol in self.globals else "function", Skip(why))

    def skip(self, name: str, kind: str, why: Exception):
        self.lib.skipped.append({"name": name, "kind": kind, "why": str(why)})

    def read(self, docs: bool = True) -> Library:
        seen, macros, variables = set(), {}, []
        for c in self.tu.cursor.get_children():
            name = c.spelling
            if not name or not self.allowed(c) or name in seen:
                continue
            if c.kind == K.FUNCTION_DECL:
                seen.add(name)
                try:
                    static = c.storage_class == cindex.StorageClass.STATIC
                    if static and not (self.package and c.get_definition()):
                        raise Skip("static inline")
                    if c.type.kind != T.FUNCTIONPROTO:
                        raise Skip("no prototype")
                    if c.type.is_function_variadic():
                        raise Skip("variadic")
                    if c.get_definition() and not static:
                        raise Skip("inline")
                    # The library does not export a hidden one.
                    if not static and cindex.conf.lib.clang_getCursorVisibility(c) == 1:
                        raise Skip("hidden symbol")
                    if not static and self.symbols[name] in names.RUNTIME:
                        raise Skip("Blood has its own function with this symbol")
                    if not static and not c_convention(c.type.get_canonical()):
                        raise Skip("calling convention")
                    d = c.get_definition() if static else c  # a prototype may leave the parameters unnamed
                    if self.symbols[name] is None:
                        raise Skip("symbol without the _ prefix")
                    f = Function(name, self.symbols[name], self.params(d), self.result(c.result_type))
                    if static or isinstance(f.result, Callback) or any(p.how == "out_callback" for p in f.params):
                        wrap.function(self.package, d, f, self.taken)
                    # `__asm__` can give any string; Blood takes less, and a quote would end the literal.
                    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", f.symbol):
                        raise Skip("symbol that Blood cannot write")
                    self.lib.functions.append(f)
                except Skip as e:
                    self.skip(name, "function", e)
            elif c.kind in (K.STRUCT_DECL, K.UNION_DECL) and c.is_definition():
                try:
                    self.record(c.type)
                except Skip as e:
                    self.skip(name, "union" if c.kind == K.UNION_DECL else "struct", e)
            elif c.kind == K.TYPEDEF_DECL and c.underlying_typedef_type.get_canonical().kind == T.RECORD:
                if is_va_list(c.underlying_typedef_type):  # a struct on arm64 Linux, an array on x86-64
                    continue
                try:
                    self.record(c.type)
                except Skip as e:
                    self.skip(name, "typedef", e)
            elif c.kind == K.VAR_DECL:
                seen.add(name)
                if self.package:
                    variables.append(c)
                else:
                    self.skip(name, "variable", Skip("global variable"))
            elif c.kind == K.MACRO_DEFINITION:
                macros[name] = c  # the last definition counts
        for c in variables:
            self.variable(c)
        if unused := [x for x, _ in self.overrides if x not in self.matched]:
            fix = "write function.parameter as in bindings.blood, without r#; * matches any text"
            raise Failure("no parameter matches --pointer or --array", fix, unused)
        self.compile_wrappers()
        self.constants(macros, seen)
        lib = self.lib
        used = names.reserved(self.taken) | {*lib.structs, *lib.opaque}  # types come first
        for c, blood in zip(lib.constants, names.unique([c.name for c in lib.constants], used), strict=True):
            c.blood = blood
        lib.macros, lib.probe = self.macros, names.probe_prefix(self.taken | self.linked)
        if docs:
            bound = {x.name for x in (*lib.functions, *lib.constants)} | lib.structs.keys() | lib.opaque.keys()
            lib.docs = comments.collect(self.tu, self.typedefs, self.fields, bound, self.records)
        return self.lib
