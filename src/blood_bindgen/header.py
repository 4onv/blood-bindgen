"""Read a C header with libclang into the model."""

import fnmatch
import os
import re
import subprocess

from clang import cindex
from clang.cindex import CursorKind as K
from clang.cindex import TypeKind as T

from . import comments, probes, wrap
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
FUNCTION_TYPES = (T.FUNCTIONPROTO, T.FUNCTIONNOPROTO)
ARRAY_TYPES = (T.CONSTANTARRAY, T.INCOMPLETEARRAY, T.VARIABLEARRAY)
# A pointer next to an integer with one of these names is an array: `S *items, int count`, `void *out, size_t outSize`.
ELEMENTS = r"(?i:^(n|argc|nmemb)$|(count|len|length)$|(^|_)num$)|[a-z]Num$|^(n|num)(_|[A-Z])"
COUNT = re.compile(ELEMENTS + r"|(?i:^sz$|(size|capacity|bytes?)$)")
ELEMENTS = re.compile(ELEMENTS)
VA_LIST = re.compile(r"\b(__builtin_|__gnuc_)?va_list\b|\b__va_list_tag\b")


class Skip(Exception):
    pass


def round_up(n: int, to: int) -> int:
    return -(-n // to) * to


def fixed(t):
    """Blood refuses a typed pointer to CLong, CSize or COff, or to a struct that has one."""
    return Scalar(FIXED[t.kind], t.size) if isinstance(t, Scalar) and t.kind in FIXED else t


class Reader:
    def __init__(
        self,
        header: str,
        allow: list[str],
        include: list[str],
        define: list[str],
        before: list[str],
        package: str | None = None,
    ):
        if not os.path.isfile(header):
            raise Failure("header not found", "pass the path of an existing C header", [header])
        # Absolute, because the C probes are compiled from other folders.
        self.header = os.path.abspath(header)
        self.allow = allow
        self.package = package  # set by --wrap
        self.include = [os.path.abspath(p) for p in include]
        self.cflags = [f"-I{p}" for p in self.include] + [f"-D{d}" for d in define]
        for h in before:
            self.cflags += ["-include", h]
        self.lib = Library()
        self.tu = self.parse()
        self.typedefs: dict[str, str] = {}  # struct USR -> typedef name
        self.lent: set[str] = set()  # USRs of structs that C hands out by pointer
        self.symbols: dict[str, str] = {}  # function -> linker symbol, which a redeclaration may change
        self.scan()

    def parse(self):
        try:
            resources = subprocess.run(
                ["clang", "-print-resource-dir"], capture_output=True, text=True, check=True
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError) as e:
            raise Failure("clang is not available", "install clang and put it on PATH", [str(e)]) from e
        tu = cindex.Index.create().parse(
            self.header,
            # The pip libclang may be older than clang and fail on its intrinsics, which no library API needs.
            args=["-x", "c", "-D__IMMINTRIN_H", "-isystem", resources + "/include", *self.cflags],
            options=cindex.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD,
        )
        bad = [str(d) for d in tu.diagnostics if d.severity >= 3]
        if bad:
            text = "\n".join(bad)
            if "file not found" in text:
                fix = "pass the missing folders with -I"
            elif "unknown type name" in text:
                fix = "include the header that declares the type first, for example --include stdio.h"
            else:
                fix = "define the macros that the header expects with -D"
            raise Failure("clang could not parse the header", fix, bad[:5])
        return tu

    def allowed(self, c) -> bool:
        """Without --allow: only what the header itself declares, not what it includes."""
        if self.allow:
            return any(fnmatch.fnmatchcase(c.spelling, p) for p in self.allow)
        return c.location.file is not None and c.location.file.name == self.header

    def scan(self):
        for c in self.tu.cursor.get_children():
            if c.kind == K.TYPEDEF_DECL:
                t = c.underlying_typedef_type.get_canonical()
                if t.kind == T.RECORD and not t.is_const_qualified():
                    self.typedefs.setdefault(t.get_declaration().get_usr(), c.spelling)
            elif c.kind == K.FUNCTION_DECL and self.allowed(c):
                self.symbols[c.spelling] = c.mangled_name
                # `S *new()` or `int open(S **out)`: S belongs to C, so a copy of it must never go back.
                out = [a.type.get_canonical().get_pointee() for a in c.get_arguments()]
                self.lend([c.result_type.get_canonical(), *out])
            elif c.kind == K.VAR_DECL and self.package and self.allowed(c):
                self.lend([c.type.get_canonical()])

    def lend(self, types):
        for t in types:
            p = t.get_pointee()
            if t.kind == T.POINTER and p.kind == T.RECORD and not p.is_const_qualified():
                self.lent.add(p.get_declaration().get_usr())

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

    def record(self, t) -> str:
        """Name of a struct; reads it the first time."""
        d = t.get_canonical().get_declaration()
        if d.kind == K.UNION_DECL:
            raise Skip("union")
        if d.spelling == "__va_list_tag":
            raise Skip("va_list")
        typedef = self.typedefs.get(d.get_usr())
        name = typedef or d.spelling
        if not re.fullmatch(r"\w+", name):
            raise Skip("anonymous struct")
        lib = self.lib
        if name in lib.structs or name in lib.opaque:
            return name
        full = d.get_definition()
        if full is None:
            lib.opaque[name] = True
            return name
        try:
            fields, members = self.layout(full.type)
            c_name = name if typedef else f"struct {name}"
            lib.structs[name] = Struct(name, c_name, full.type.get_size(), full.type.get_align(), fields, members)
        except Skip as e:
            lib.opaque[name] = True
            lib.skipped.append(
                {"name": name, "kind": "struct", "why": str(e), "effect": "opaque, usable only behind a pointer"}
            )
        return name

    def layout(self, t):
        """The fields of the Blood struct, and the members of the C struct that need accessors."""
        size, align = t.get_size(), t.get_align()
        plain, others, end, widest = [], [], 0, 1  # plain and others: (offset in bytes or bits, ...)
        bitfields = packed = shifted = False
        for f in t.get_fields():
            offset, natural = f.get_field_offsetof(), f.type.get_align()
            if f.is_bitfield():
                bitfields = True
                if not f.spelling:
                    continue  # only padding
                scalar = self.scalar(f.type)
                if not scalar:
                    raise Skip(f"type {f.type.spelling}")
                if f.type.is_const_qualified():
                    raise Skip(f"const bit-field {f.spelling}")
                others.append((f.spelling, fixed(scalar), offset, f.get_bitfield_width()))
            else:
                value = self.value(f.type, in_struct=True)
                packed |= offset % (8 * natural) != 0
                shifted |= offset != 8 * round_up(end, natural)
                end = offset // 8 + f.type.get_size()
                if offset % (8 * natural) == 0 and natural <= align:
                    plain.append((offset // 8, f, value, f.type.get_size(), natural))
                else:
                    others.append(self.unaligned(f, value))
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
            others += [self.unaligned(f, value) for _, f, value, _, _ in plain]
            plain, unit = [], align
        fields, members, cursor = [], [], 0
        for offset, f, value, width, natural in [*plain, (size, None, None, 0, align)]:
            inside = [m for m in others if 8 * cursor <= m[2] < 8 * offset]
            if inside or offset != round_up(cursor, natural):
                storage = f"bits{cursor}_"
                fields.append((storage, Storage((offset - cursor) // unit, unit)))
                members += [Member(n, v, storage, at - 8 * cursor, w) for n, v, at, w in inside]
            if f is not None:
                fields.append((f.spelling, value))
            cursor = offset + width
        for names in ([n for n, _ in fields], [x for m in members for x in (m.name, f"set_{m.name}")]):
            if len(names) != len(set(names)):
                raise Skip("names clash with the generated ones")
        return fields, members

    def unaligned(self, f, value):
        """A member that gets accessors: (name, type, offset in bits, bits of one value)."""
        element = value.element if isinstance(value, Array) else value
        if not isinstance(element, (Scalar, Address)):
            raise Skip(f"unaligned member {f.spelling}")
        if f.type.is_const_qualified():
            raise Skip(f"const unaligned member {f.spelling}")
        c = f.type.get_canonical()
        width = c.element_type.get_size() if isinstance(value, Array) else c.get_size()
        return f.spelling, value, f.get_field_offsetof(), 8 * width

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

    def value(self, t, in_struct: bool = False):
        c = t.get_canonical()
        if c.kind == T.CONSTANTARRAY:
            if not c.element_count:
                raise Skip("zero-length array")
            return Array(self.value(c.element_type, in_struct), c.element_count)
        if c.kind == T.POINTER:
            return Address() if in_struct else self.pointer(t)
        if c.kind == T.RECORD:
            name = self.record(t)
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
        args = tuple(self.value(x) for x in f.argument_types())
        r = f.get_result()
        return Callback(args, None if r.kind == T.VOID else self.value(r))

    def params(self, function) -> list[Param]:
        arguments = list(function.get_arguments())
        counts = [bool(COUNT.search(a.spelling)) and self.is_integer(a) for a in arguments]
        pointers = [a.type.get_canonical().kind in (T.POINTER, *ARRAY_TYPES) for a in arguments]
        # `void *realloc(void *p, size_t size)`: what comes back may be the pointer that went in.
        gives_back = function.result_type.get_canonical().kind == T.POINTER
        params = []
        for i, a in enumerate(arguments):
            after = i + 1 < len(counts) and counts[i + 1]
            # `int n, S *items`, unless n already counts the pointer before it.
            before = i > 0 and counts[i - 1] and not (i > 1 and pointers[i - 2])
            counted = after or before
            if counted and gives_back and a.type.get_canonical().get_pointee().kind == T.VOID:
                counted = False
            if counted and a.type.get_canonical().get_pointee().kind == T.POINTER:
                # `char **lines, int count` is an array, but `void **out, size_t size` is one pointer.
                counted = bool(ELEMENTS.search(arguments[i + 1 if after else i - 1].spelling))
            params.append(self.param(a.spelling, a.type, counted))
        return params

    def is_integer(self, a) -> bool:
        scalar = self.scalar(a.type)
        return bool(scalar) and scalar.kind not in ("bool", "f32", "f64")

    def param(self, name: str, t, counted: bool) -> Param:
        c = t.get_canonical()
        if VA_LIST.search(t.spelling):
            raise Skip("va_list")
        if c.kind in FUNCTION_TYPES:  # `int f(int g(int))` is a pointer too
            return Param(name, "value", self.callback(c))
        if c.kind in ARRAY_TYPES:
            p = c.element_type.get_canonical()
            if p.kind not in INTS:
                raise Skip("array parameter")
            return Param(name, "slice" if p.is_const_qualified() else "mut_slice", self.pointee(c.element_type))
        if c.kind != T.POINTER:
            return Param(name, "move" if c.kind == T.RECORD else "value", self.value(t))
        p = c.get_pointee()
        const = p.is_const_qualified()
        if p.kind in FUNCTION_TYPES:
            return Param(name, "value", self.callback(p))
        if p.kind == T.VOID:
            return Param(name, "bytes" if const else "mut_bytes" if counted else "void_pointer")
        if p.kind == T.RECORD:
            target = self.pointee(p)
            known = isinstance(target, Record) and target.name in self.lib.structs
            if not known or p.get_declaration().get_usr() in self.lent:
                return Param(name, "nullable", self.pointer(c))
            if counted:
                return Param(name, "slice" if const else "mut_slice", target)
            return Param(name, "nullable" if const else "out", target)
        if const and p.kind == T.CHAR_S:
            return Param(name, "nullable", CString())
        if p.kind == T.POINTER:
            if p.get_pointee().kind in FUNCTION_TYPES:
                # One slot can be lent. An array of them cannot.
                if not self.package or const or counted:
                    raise Skip("pointer to a function pointer")
                return Param(name, "out_callback", self.callback(p.get_pointee()))
            if const or counted or name in ("argv", "envp"):
                raise Skip("array of pointers")
            return Param(name, "out", self.pointer(p))
        # Not the canonical pointee, which would turn size_t into unsigned long.
        target = self.pointee(t.get_pointee() if t.kind == T.POINTER else p)
        return Param(name, "slice" if const else "mut_slice", target)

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
        return CString() if p.is_const_qualified() and p.kind == T.CHAR_S else self.pointer(c)

    # Walk

    def enums(self, cursor):
        """Also the enums declared inside structs, which are global in C."""
        for c in cursor.get_children():
            if c.kind == K.ENUM_DECL and c.is_definition():
                yield c
            elif c.kind in (K.STRUCT_DECL, K.UNION_DECL):
                yield from self.enums(c)

    def variable(self, c):
        """A function that reads a global variable, and one that writes it unless it is const."""
        t = c.type.get_canonical()
        try:
            if t.kind in ARRAY_TYPES:
                raise Skip("array variable")
            # Every C file has its own copy of a static one.
            if c.storage_class == cindex.StorageClass.STATIC and not t.is_const_qualified():
                raise Skip("static variable")
            value = self.result(c.type)
            self.lib.functions.append(wrap.getter(self.package, c, value))
        except Skip as e:
            self.skip(c.spelling, "variable", e)
            return
        if t.is_const_qualified():
            return
        name = f"set_{c.spelling}"
        try:
            if any(f.name == name for f in self.lib.functions):
                raise ValueError("the name is taken")
            self.lib.functions.append(wrap.setter(self.package, c, value))
        except ValueError as e:
            self.skip(name, "variable", e)

    def compile_wrappers(self):
        for f in wrap.rejected(self.header, self.cflags, self.lib.functions):
            self.lib.functions.remove(f)
            self.skip(f.name, "function", Skip("C cannot compile the wrapper"))

    def skip(self, name: str, kind: str, why: Exception):
        self.lib.skipped.append({"name": name, "kind": kind, "why": str(why)})

    def read(self) -> Library:
        seen, macros, function_macros, variables = set(), [], [], []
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
                    f = Function(name, self.symbols[name], self.params(c), self.result(c.result_type))
                    if static or isinstance(f.result, Callback) or any(p.how == "out_callback" for p in f.params):
                        wrap.function(self.package, c, f)
                    self.lib.functions.append(f)
                except Skip as e:
                    self.skip(name, "function", e)
            elif c.kind == K.STRUCT_DECL and c.is_definition():
                try:
                    self.record(c.type)
                except Skip as e:
                    self.skip(name, "struct", e)
            elif c.kind == K.TYPEDEF_DECL and c.underlying_typedef_type.get_canonical().kind == T.RECORD:
                try:
                    self.record(c.type)
                except Skip as e:
                    self.skip(name, "typedef", e)
            elif c.kind == K.UNION_DECL and c.is_definition():
                seen.add(name)
                self.skip(name, "union", Skip("union"))
            elif c.kind == K.VAR_DECL:
                seen.add(name)
                if self.package:
                    variables.append(c)
                else:
                    self.skip(name, "variable", Skip("global variable"))
            elif c.kind == K.MACRO_DEFINITION:
                if cindex.conf.lib.clang_Cursor_isMacroFunctionLike(c):
                    function_macros.append(name)
                elif len(list(c.get_tokens())) > 1:
                    macros.append(name)
        for c in variables:
            self.variable(c)
        self.compile_wrappers()
        for name in function_macros:
            if name not in seen:  # a macro may shadow a real function, which is bound
                self.skip(name, "macro", Skip("function-like macro"))
        for c in self.enums(self.tu.cursor):
            if self.allowed(c) or any(map(self.allowed, c.get_children())):
                kind = INTS[c.enum_type.get_canonical().kind]
                kind = FIXED.get(kind, kind)
                self.lib.constants += [
                    Constant(e.spelling, kind, e.enum_value) for e in c.get_children() if self.allowed(e)
                ]
        known = {c.name for c in self.lib.constants}
        macros = [m for m in dict.fromkeys(macros) if m not in known and m not in seen]
        values, rejected = probes.evaluate_constants(self.header, self.cflags, macros)
        for name, why in rejected.items():
            self.skip(name, "macro", Skip(why))
        self.lib.constants += values
        self.lib.docs = comments.collect(self.tu, self.typedefs)
        return self.lib
