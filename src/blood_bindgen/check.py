"""Compare hand-written Blood declarations with a C header.

A declaration is correct only if every part of it was compared. What cannot be compared is `unchecked`.
"""

import pathlib
import re

from clang.cindex import CursorKind as K
from clang.cindex import TypeKind as T

from . import comments, source
from .header import ARRAY_TYPES, FUNCTION_TYPES, INTS, Reader, read_only
from .model import Failure
from .source import Type

# Blood scalar -> (class, size, signed). Sizes are those of std.mem.size_of on Linux x86-64.
SCALARS = {f"{s}{bits}": ("int", bits // 8, s == "i") for s in "iu" for bits in (8, 16, 32, 64)}
SCALARS |= {"f32": ("float", 4, True), "f64": ("float", 8, True), "bool": ("bool", 1, False)}
SCALARS |= {"CLong": ("int", 8, True), "CSsize": ("int", 8, True), "COff": ("int", 8, True)}
SCALARS |= {"CULong": ("int", 8, False), "CSize": ("int", 8, False)}
POINTERS = ("Ptr", "MutPtr", "CFn")
UNTYPED = (Type("()"), Type("u8"), Type("i8"))
BYTES = (T.CHAR_S, T.SCHAR, T.UCHAR)


class Wrong(Exception):
    pass


class Unknown(Exception):
    pass


def text(t: Type) -> str:
    if t.name == "[]":
        return f"[{text(t.args[0])}]" if t.extra is None else f"[{text(t.args[0])}; {t.extra}]"
    if t.name == "fn":
        args = ", ".join(f"{mode} {text(a)}".lstrip() for mode, a in t.args)
        return f"fn({args})" + (f" -> {text(t.extra)}" if t.extra else "")
    return t.name + (f"<{', '.join(map(text, t.args))}>" if t.args else "")


def unqualified(c):
    """The record type without `const` or `volatile`."""
    return c.get_canonical().get_declaration().type.get_canonical()


def norm(name: str) -> str:
    return name.replace("_", "").lower()


class Checker:
    def __init__(self, reader: Reader, structs: dict[str, source.Struct], chosen: dict[str, str]):
        self.structs = structs
        self.functions, self.records = {}, {}  # symbol -> cursor; C name -> type
        tags = {}
        for c in reader.tu.cursor.get_children():
            if c.kind == K.FUNCTION_DECL:
                self.functions[c.mangled_name] = c  # the last declaration knows the most
            elif c.kind == K.TYPEDEF_DECL and c.underlying_typedef_type.get_canonical().kind == T.RECORD:
                self.records[c.spelling] = unqualified(c.underlying_typedef_type)
            elif c.kind == K.STRUCT_DECL and c.spelling:
                tags.setdefault(c.spelling, c.type.get_canonical())
        for name, t in tags.items():
            if self.records.setdefault(name, t) != t:  # a typedef of another struct has the name
                self.records[f"struct {name}"] = t
        self.chosen = {}
        for blood, c in chosen.items():
            record = c if c in self.records else c.removeprefix("struct ")
            if blood not in structs or record not in self.records:
                raise Failure("unknown name in --struct", "pass --struct BloodStruct=CStruct", [f"{blood}={c}"])
            self.chosen[blood] = self.records[record]
        self.uses: dict[str, list] = {}  # Blood struct -> C records it stands for in signatures
        self.open: set = set()
        self.ours: set = set()  # Blood structs that C only sees as `void *`
        self.notes: list = []  # what a declaration does not state, so nothing could be compared

    def declared(self, t: Type):
        """A type that the files do not declare can be anything."""
        if t.name not in (*SCALARS, *POINTERS, *self.structs, "()", "[]", "CStr", "Option", "fn"):
            raise Unknown(f"{text(t)} is not declared in the files given")

    def handle(self, name: str) -> bool:
        s = self.structs.get(name)
        return bool(s) and s.repr == "transparent" and [t for _, t in s.fields] == [Type("u64")]

    def placeholder(self, name: str) -> bool:
        """An opaque struct: only good behind a pointer."""
        s = self.structs.get(name)
        return bool(s) and len(s.fields) == 1 and s.fields[0][1] == Type("u8") and "opaque" in s.fields[0][0]

    # Values: scalars and pointers, as arguments, results and struct members

    def value(self, b: Type, c, bytes_ok: bool = False):
        if b.name == "Option" and len(b.args) == 1:
            if b.args[0].name not in (*POINTERS, "CStr") and not self.handle(b.args[0].name):
                raise Unknown(f"Option<{text(b.args[0])}> has no C equivalent")
            b = b.args[0]
        c = c.get_canonical()
        pointer = c.kind == T.POINTER
        differ = f"Blood has {text(b)}, C has {c.spelling}"
        if self.handle(b.name):
            if not pointer and not (c.kind in INTS and c.get_size() == 8):
                raise Wrong(differ)
            if pointer:
                self.notes.append(f"{b.name} does not say what {c.spelling} points to")
        elif b.name == "CStr":
            if not pointer or c.get_pointee().get_canonical().kind not in BYTES:
                raise Wrong(differ)
        elif b.name in ("Ptr", "MutPtr") and len(b.args) == 1:
            if not pointer:
                raise Wrong(differ)
            self.target(b.args[0], c.get_pointee())
        elif b.name == "CFn" and len(b.args) == 1 and b.args[0].name == "fn":
            if not pointer or c.get_pointee().get_canonical().kind != T.FUNCTIONPROTO:
                raise Wrong(differ)
            self.callback(b.args[0], c.get_pointee().get_canonical())
        elif b.name in SCALARS:
            kind, size, signed = SCALARS[b.name]
            if b.name == "u64" and pointer:
                self.notes.append(f"u64 does not say what {c.spelling} points to")
                return
            if c.kind == T.ENUM:
                enum = c.get_declaration()
                negative = any(
                    e.enum_value < 0 for e in enum.get_children() if comments.kind(e) == K.ENUM_CONSTANT_DECL
                )
                if kind != "int" or size != c.get_size() or (negative and not signed):
                    raise Wrong(differ)
                return
            ctype = INTS.get(c.kind)
            if not ctype:
                raise Wrong(differ) if pointer or c.kind == T.RECORD else Unknown(f"C type {c.spelling}")
            theirs = SCALARS[{"long": "i64", "ulong": "u64"}.get(ctype, ctype)]
            if (kind, size, signed) != theirs and not (bytes_ok and c.kind == T.CHAR_S and b.name == "u8"):
                raise Wrong(differ)
        else:
            self.declared(b)
            raise Unknown(f"type {text(b)}")

    def target(self, b: Type, c):
        """What a raw pointer points to."""
        c = c.get_canonical()
        if b.name == "CStr" and c.kind != T.VOID:  # in Blood memory it also has a length
            raise Wrong(f"CStr takes 16 bytes, C's {c.spelling} takes {c.get_size()}: use Ptr<i8>")
        if b == Type("()") or (b in UNTYPED and c.kind not in BYTES):
            if c.kind != T.VOID:  # an untyped pointer: Blood cannot read it without std.Unsafe
                self.notes.append(f"{text(b)} does not say that the pointer is to {c.spelling}")
            return
        if c.kind == T.VOID:
            return
        if c.kind == T.RECORD:
            self.declared(b)
            if b.name not in self.structs:
                raise Wrong(f"Blood points to {text(b)}, C to {c.spelling}")
            if not self.placeholder(b.name):
                return self.same_struct(b.name, c)
            first = self.uses.setdefault(b.name, [unqualified(c)])[0]
            if first != unqualified(c):
                raise Unknown(f"the opaque {b.name} stands for {first.spelling} and for {c.spelling}")
        elif c.kind in FUNCTION_TYPES:
            raise Unknown("pointer to a function")
        elif b.name == "Option":
            raise Wrong(f"{text(b)} takes {self.layout_of(b)[0]} bytes, C's {c.spelling} takes {c.get_size()}")
        else:
            self.value(b, c, bytes_ok=True)

    def callback(self, b: Type, c):
        args = list(c.argument_types())
        for _, a in b.args:
            if a.name in ("[]", "closure", "Ctx"):
                raise Unknown(f"a callback with a {text(a)} parameter")
        if c.is_function_variadic() or len(args) != len(b.args):
            raise Wrong(f"the callback takes {len(b.args)} arguments in Blood, {len(args)} in C")
        for (mode, a), t in zip(b.args, args, strict=True):
            if mode == "mut":  # our struct, where C passes a pointer
                self.declared(a)
                if a.name not in self.structs or self.handle(a.name):
                    raise Unknown(f"a callback with a mut {text(a)} parameter")
                pointee = t.get_canonical().get_pointee()
                if pointee.is_const_qualified():
                    raise Unknown(f"C passes {t.spelling}, const, and Blood may write to it")
                self.lend(a.name, mode, t.get_canonical())
            elif t.get_canonical().kind == T.RECORD:
                self.declared(a)
                if mode != "move" or a.name not in self.structs:
                    raise Wrong(f"the callback takes {t.spelling} by value, Blood has {text(a)}")
                self.same_struct(a.name, t.get_canonical())
            else:
                self.value(a, t)
        result = c.get_result().get_canonical()
        if (result.kind == T.VOID) != (b.extra in (None, Type("()"))):
            raise Wrong(f"the callback returns {result.spelling} in C")
        if result.kind == T.RECORD:
            self.declared(b.extra)
            self.same_struct(b.extra.name, result)
        elif result.kind != T.VOID:
            self.value(b.extra, result)

    # Structs

    def same_struct(self, name: str, c):
        """`name` stands for the C record `c`, because a signature says so."""
        c = unqualified(c)
        uses = self.uses.setdefault(name, [])
        if c not in uses:
            uses.append(c)
        wanted = self.chosen.get(name, uses[0])
        if wanted != c:
            raise Wrong(f"{name} stands for {wanted.spelling} elsewhere, and here C has {c.spelling}")
        if (name, c.spelling) in self.open:
            return  # a struct that points to itself
        self.open.add((name, c.spelling))
        try:
            differences = self.compare(name, c)
        finally:
            self.open.discard((name, c.spelling))
        if differences:
            raise Wrong(f"struct {name} differs from {c.spelling}: {differences[0]}")

    def layout_of(self, t: Type, seen: tuple = ()) -> tuple[int, int, list]:
        """(size, alignment, [(offset, Blood type)]) of a repr(C) member."""
        if t.name == "[]" and t.extra is not None:
            size, align, leaves = self.layout_of(t.args[0], seen)
            return size * t.extra, align, [(i * size + o, x) for i in range(t.extra) for o, x in leaves]
        if t.name in SCALARS:
            return SCALARS[t.name][1], SCALARS[t.name][1], [(0, t)]
        if t.name in POINTERS or self.handle(t.name):
            return 8, 8, [(0, t)]
        if t.name == "CStr":
            return 16, 8, [(0, t)]
        if t.name == "Option" and len(t.args) == 1:
            size, align, _ = self.layout_of(t.args[0], seen)
            return size + align, align, [(0, t)]
        s = self.structs.get(t.name)
        if not s or s.problem or s.repr != "C" or t.name in seen:
            raise Unknown(f"layout of {text(t)}" + (f": {s.problem}" if s and s.problem else ""))
        end, widest, leaves = 0, 1, []
        for _, member in s.fields:
            size, align, inner = self.layout_of(member, (*seen, t.name))
            end = (end + align - 1) // align * align
            leaves += [(end + o, x) for o, x in inner]
            end, widest = end + size, max(widest, align)
        return (end + widest - 1) // widest * widest, widest, leaves

    def members(self, t, base: int = 0, array: bool = False):
        """(offset, type, inside an array) of every scalar or pointer in a C type."""
        t = t.get_canonical()
        if t.kind == T.CONSTANTARRAY:
            for i in range(t.element_count):
                yield from self.members(t.element_type, base + i * t.element_type.get_size(), True)
        elif t.kind == T.INCOMPLETEARRAY:
            raise Unknown("flexible array member")
        elif t.kind == T.RECORD:
            if t.get_declaration().kind == K.UNION_DECL:
                raise Unknown("union")
            for f in t.get_fields():
                if f.is_bitfield() or not f.spelling or f.is_anonymous():
                    raise Unknown("bit-field or anonymous member")
                yield from self.members(f.type, base + f.get_field_offsetof() // 8, array)
        else:
            yield base, t, array

    def compare(self, name: str, c) -> list[str]:
        """Differences between a Blood struct and a C record."""
        if c.get_declaration().get_definition() is None:
            raise Unknown(f"{c.spelling} is opaque: the header does not give its layout")
        if self.structs[name].repr != "C":
            union = "union" in self.structs[name].repr
            raise Unknown(f"{name} is a union, which is not compared" if union else f"{name} is not @repr(C)")
        size, align, ours = self.layout_of(Type(name))
        theirs = list(self.members(c))
        differences = []
        if (size, align) != (c.get_size(), c.get_align()):
            differences.append(f"size {size} align {align} in Blood, size {c.get_size()} align {c.get_align()} in C")
        if len(ours) != len(theirs):
            count = f"{len(ours)} values in Blood, {len(theirs)} in C"
            if differences:
                return [*differences, count]
            raise Unknown(f"same size, but {count}: padding or a blob cannot be compared one to one")
        mine = [norm(f) for f, _ in self.structs[name].fields]
        cs = [norm(f.spelling) for f in c.get_fields()]
        if len(mine) == len(cs):
            moved = [f for i, f in enumerate(mine) if f in cs and cs.index(f) != i]
            if moved:
                differences.append(f"fields in another order: {', '.join(moved)}")
        unknown = None
        for (offset, b), (at, t, array) in zip(ours, theirs, strict=True):
            if offset != at:
                differences.append(f"{text(b)} at byte {offset} in Blood, {t.spelling} at byte {at} in C")
                break
            try:
                if b.name == "Option":
                    raise Wrong(f"{text(b)} takes {self.layout_of(b)[0]} bytes, C's {t.spelling} takes {t.get_size()}")
                if b.name == "CStr":
                    raise Wrong(f"CStr takes 16 bytes, C's {t.spelling} takes {t.get_size()}")
                self.value(b, t, bytes_ok=array)
            except Wrong as e:
                differences.append(f"byte {at}: {e}")
            except Unknown as e:
                unknown = e
        if unknown and not differences:
            raise unknown
        return differences

    # Functions

    def lend(self, name: str, mode: str, c):
        """`s: S` is `const S *`, `mut s: S` is `S *`, `move s: S` is `S`."""
        if mode == "move":
            if c.kind != T.RECORD:
                raise Wrong(f"Blood passes {name} by value, C takes {c.spelling}")
            return self.same_struct(name, c)
        if c.kind == T.POINTER and c.get_pointee().get_canonical().kind == T.VOID:
            if mode != "mut" and not c.get_pointee().is_const_qualified():
                raise Unknown(f"C takes {c.spelling}, not const, and Blood lends it read-only: C may write to it")
            self.layout_of(Type(name))  # Blood only passes a flat `@repr(C)` struct
            self.ours.add(name)
            self.notes.append(f"{name} goes to a {c.spelling}: its members were not compared")
            return
        if c.kind != T.POINTER or c.get_pointee().get_canonical().kind != T.RECORD:
            raise Wrong(f"Blood passes a pointer to {name}, C takes {c.spelling}")
        self.same_struct(name, c.get_pointee())
        if mode != "mut" and not c.get_pointee().get_canonical().is_const_qualified():
            raise Unknown(f"C takes {c.spelling}, not const, and Blood lends it read-only: C may write to it")

    def parameter(self, p: source.Param, args: list):
        """Compare one Blood parameter with the C arguments that start where it does."""
        b = p.type
        c = args[0].get_canonical()
        pointee = c.get_pointee().get_canonical() if c.kind == T.POINTER else None
        if c.kind in ARRAY_TYPES:
            pointee = c.element_type.get_canonical()
        elif c.kind in FUNCTION_TYPES:  # `int f(int g(int))` is a pointer too
            pointee = c
        const = pointee is not None and (pointee.is_const_qualified() or (c.kind in ARRAY_TYPES and read_only(args[0])))
        inner = b.args[0] if b.name == "Option" and len(b.args) == 1 else b
        if inner.name == "[]" and inner.extra is None:
            if pointee is None:
                raise Wrong(f"Blood passes a slice, C takes {c.spelling}")
            element = inner.args[0]
            if element.name == "CStr" and pointee.kind != T.VOID:
                raise Wrong(f"CStr takes 16 bytes, C's {pointee.spelling} takes {pointee.get_size()}: use Ptr<i8>")
            if pointee.kind == T.VOID:
                if element not in UNTYPED:
                    raise Unknown(f"C takes {c.spelling}: nothing says it holds {text(element)}")
            elif pointee.kind == T.RECORD:
                self.declared(element)
                if element.name not in self.structs:
                    raise Wrong(f"Blood passes {text(element)} elements, C takes {c.spelling}")
                self.same_struct(element.name, pointee)
            else:
                self.value(element, pointee, bytes_ok=True)
            if not p.flat:
                if b.name == "Option":
                    raise Unknown("Option of a slice without @ptr")
                length = args[1].get_canonical() if len(args) > 1 else None
                if not length or INTS.get(length.kind) not in ("ulong", "u64"):
                    raise Wrong(f"{p.name}: {text(b)} passes a pointer and a size_t, and C has no size_t after it")
            if p.mode != "mut" and not const:
                raise Unknown(f"C takes {c.spelling}, not const, and Blood lends it read-only: C may write to it")
            return
        if p.flat:
            raise Unknown("@ptr on something that is not a slice")
        self.declared(inner)
        s = self.structs.get(inner.name)
        if s and s.repr == "transparent" and not self.handle(s.name):
            raise Unknown(f"{inner.name} is a transparent struct that is not a u64 handle")
        if inner.name in self.structs and not self.handle(inner.name):
            self.lend(inner.name, p.mode, c)
        elif p.mode == "mut":
            if pointee is None:
                raise Wrong(f"Blood passes a pointer to {text(b)}, C takes {c.spelling}")
            if pointee.kind == T.RECORD:
                raise Wrong(f"Blood passes a pointer to {text(b)}, C takes {c.spelling}")
            self.value(inner, pointee)
        else:
            if c.kind in ARRAY_TYPES:
                raise Unknown(f"C array parameter {c.spelling}")
            if c.kind in FUNCTION_TYPES:
                fn = b.args[0] if inner is not b else b
                if fn.name != "CFn":
                    raise Wrong(f"Blood has {text(b)}, C has {c.spelling}")
                self.callback(fn.args[0], c)
            else:
                self.value(b, args[0])
            if inner.name == "CStr" and not const:
                raise Unknown(f"C takes {c.spelling}, not const, and a CStr may be static: C may write to it")

    def function(self, f: source.Function) -> tuple[list[str], list[str]]:
        """(differences, reasons why a part could not be compared)"""
        if f.problem:
            return [], [f.problem]
        c = self.functions.get(f.symbol)
        if c is None:
            return [], [f"the header declares no function with the symbol {f.symbol}"]
        wrong, unknown, self.notes = [], [], []

        def attempt(where: str, check):
            try:
                check()
            except Wrong as e:
                wrong.append(f"{where}: {e}")
            except Unknown as e:
                unknown.append(f"{where}: {e}")

        if c.type.kind != T.FUNCTIONPROTO:
            return [], ["C declares it without a prototype"]
        closures = [p.name for p in f.params if p.type.name in ("closure", "Ctx")]
        if closures:
            return [], [f"{', '.join(closures)}: a Blood closure or its context, which is not compared"]
        args, used = list(c.type.argument_types()), 0
        for p in f.params:
            if used >= len(args):
                break
            attempt(p.name, lambda p=p, rest=args[used:]: self.parameter(p, rest))
            used += width(p)  # from the declaration alone, so one error does not shift the ones after it
        taken = sum(map(width, f.params))
        variadic = c.type.is_function_variadic()
        if taken != len(args) and not (variadic and taken > len(args)):
            wrong.append(f"Blood passes {taken} arguments, C takes {len(args)}")
        attempt("result", lambda: self.result(f.result, c.result_type.get_canonical()))
        if variadic:
            unknown.append("variadic function: Blood declares a fixed list of arguments")
        if c.storage_class.name == "STATIC":
            wrong.append("static in the header: no library has this symbol")
        elif c.get_definition():
            unknown.append("inline or defined in the header: it may not be in the library")
        return wrong, unknown

    def result(self, b: Type | None, c):
        if c.kind == T.VOID or b in (None, Type("()")):
            if (c.kind == T.VOID) != (b in (None, Type("()"))):
                raise Wrong(f"Blood returns {text(b) if b else 'nothing'}, C returns {c.spelling}")
        elif c.kind == T.RECORD:
            self.declared(b)
            if b.name not in self.structs or self.handle(b.name):
                raise Wrong(f"Blood returns {text(b)}, C returns {c.spelling} by value")
            self.same_struct(b.name, c)
        else:
            self.value(b, c)

    # Report

    def candidates(self, name: str) -> tuple[list, str]:
        if name in self.chosen:
            return [self.chosen[name]], "--struct"
        if name in self.uses:
            return self.uses[name], "use in signatures"
        if name in self.records:
            return [self.records[name]], "same name"
        ours = norm(name).removeprefix("raw")
        # `struct Foo` next to a `typedef struct Bar Foo` is kept by both names: a guess cannot tell them apart.
        found = [(norm(n.removeprefix("struct ")), t) for n, t in self.records.items()]
        # By type: `_Foo` and its typedef `Foo` are one struct, `struct Foo` and another's `Foo` are two.
        alike = {t.spelling: t for n, t in found if n == ours}
        alike = alike or {t.spelling: t for n, t in found if n.endswith(ours) and len(ours) > 3}
        return list(alike.values()), "similar name"

    def struct(self, s: source.Struct) -> tuple[str, dict]:
        entry = {"struct": s.name}
        if "union" in s.repr:
            return "unchecked", {**entry, "why": f"{s.name} is a union, which is not compared"}
        found, how = self.candidates(s.name)
        if len(found) != 1:
            why = "no C struct with a matching name" if not found else "more than one C struct could be this one"
            return "unchecked", {**entry, "why": f"{why}: pass --struct {s.name}=NAME"}
        entry |= {"c": found[0].spelling, "matched_by": how}
        try:
            if s.problem:
                raise Unknown(s.problem)
            differences = self.compare(s.name, found[0])
        except Unknown as e:
            return "unchecked", {**entry, "why": str(e)}
        if not differences:
            return "correct", entry
        if how == "similar name":
            why = f"differs, but the pair is a guess: {differences[0]}. Confirm it with --struct"
            return "unchecked", {**entry, "why": why}
        return "incorrect", {**entry, "differences": differences}


def width(p: source.Param) -> int:
    """How many C arguments a Blood parameter is: a slice without @ptr is a pointer and a length."""
    t = p.type.args[0] if p.type.name == "Option" and len(p.type.args) == 1 else p.type
    return 2 if t.name == "[]" and t.extra is None and not p.flat else 1


def names(t: Type):
    """The types that a member is made of."""
    yield t.name
    if t.name == "[]":
        yield from names(t.args[0])


def check(header: str, files: list[str], include, define, before, pairs: list[str]) -> dict:
    texts = []
    for name in files:
        try:
            texts.append(pathlib.Path(name).read_text())
        except OSError as e:
            raise Failure("bindings not found", "pass the path of an existing Blood file", [str(e)]) from e
        except UnicodeDecodeError as e:
            raise Failure("bindings are not UTF-8", "save the Blood file as UTF-8", [f"{name}: {e}"]) from e
    chosen = dict(p.split("=", 1) for p in pairs if re.fullmatch(r"\w+=(struct )?\w+", p))
    if len(chosen) != len(pairs):
        raise Failure("invalid --struct", "pass --struct BloodStruct=CStruct", pairs)
    try:
        functions, structs = source.read(texts)
    except source.Unreadable as e:
        raise Failure("could not read the Blood file", "check it with `blood check`", [str(e)]) from e
    reader = Reader(header, [], include, define, before)
    checker = Checker(reader, structs, chosen)
    report = {"ok": True, "correct": [], "incorrect": [], "unchecked": []}
    # `fn name() -> CFn<...>` with the symbol of a `@c_fn` gives C one of our own functions.
    defined = {m for text in texts for m in re.findall(r'@c_fn\("(\w+)"\)', re.sub(r"//.*", "", text))}
    for f in functions:
        getter = f.by_attribute and not f.params and f.result and "CFn" in text(f.result)
        if getter and f.symbol in defined and f.symbol not in checker.functions:
            continue
        checker.notes = []
        wrong, unknown = checker.function(f)
        entry = {"function": f.name, "symbol": f.symbol}
        if wrong:
            report["incorrect"].append({**entry, "differences": wrong})
        elif unknown:
            report["unchecked"].append({**entry, "why": "; ".join(unknown)})
        else:
            notes = sorted(set(checker.notes))
            report["correct"].append(entry | ({"not_stated": notes} if notes else {}))
    holders: dict[str, set] = {}
    for s in structs.values():
        for _, t in s.fields:
            for name in names(t):
                holders.setdefault(name, set()).add(s.name)
    results = {}
    for s in structs.values():
        if s.repr == "transparent" or checker.placeholder(s.name):
            continue
        if s.name in checker.ours and not checker.candidates(s.name)[0]:
            continue
        if s.name == "Address" and s.fields == [("bits", Type("u64"))]:
            continue  # the helper that stands for any pointer: checked where it is used
        if s.repr != "C" and "union" not in s.repr and s.name not in checker.uses:
            continue  # an ordinary Blood struct
        results[s.name] = checker.struct(s)
    for name, (kind, entry) in results.items():
        held = holders.get(name, set())
        covered = held and all(results.get(h, ("",))[0] == "correct" for h in held)
        if kind != "unchecked" or name in checker.uses or name in chosen or not covered:
            report[kind].append(entry)  # else: compared as part of the structs that hold it
    if not any(report[k] for k in ("correct", "incorrect", "unchecked")):
        raise Failure("nothing to check", "pass files with an `extern service` or a @repr(C) struct", files)
    report["ok"] = not report["incorrect"]
    return report
