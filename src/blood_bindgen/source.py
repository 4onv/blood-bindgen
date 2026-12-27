"""Read the `extern service` and `struct` declarations of Blood files that we did not generate."""

import bisect
import contextlib
import itertools
import re
import struct as struct_
from dataclasses import dataclass, field

TOKEN = re.compile(
    r"""(//[^\n]*)"""
    r"""|(r(?P<pounds>\#*)"[\s\S]*?"(?P=pounds)|"(?:\\.|[^"\\])*"|'(?:\\.[^'\n]*|[^'\\\n])')"""
    r"""|(->|@?(?:r\#)?[A-Za-z_]\w*(?:\.(?:r\#)?[A-Za-z_]\w*)*|\d\w*|\S)"""
)
# Names that a namespace in front turns into the name of another type.
BUILTIN = re.compile(r"[iu](8|16|32|64)|f32|f64|bool|C(Long|Size|Ssize|Off|ULong|Str|Fn)|(Mut)?Ptr|Option")


class Unreadable(Exception):
    at = (0, 0)  # (index of the file, line)


@dataclass(frozen=True)
class Type:
    name: str  # "[]" for a slice or array, "()", "fn", or the name without std.ffi.
    args: tuple = ()  # element, type arguments, or ((mode, type), ...) of a fn
    extra: object = None  # array length, or result of a fn


@dataclass
class Param:
    name: str
    mode: str  # "", "mut" or "move"
    flat: bool  # @ptr
    type: Type


@dataclass
class Function:
    name: str  # Service.function
    symbol: str
    params: list
    result: Type | None
    problem: str = ""
    by_attribute: bool = False  # the symbol is from `@c_symbol`: with `= "..."` Blood calls it
    fails: bool = False
    fixed: int | None = None  # how many parameters come before `...`
    at: tuple = ()  # (index of the file, line)


@dataclass
class Struct:
    name: str
    repr: str  # "C", "transparent" or ""
    fields: list
    problem: str = ""
    at: tuple = field(default=(), compare=False)  # the same struct in two files is still the same


@dataclass
class Constant:
    name: str
    type: str  # "" if Blood infers it
    value: int | float | str | None  # None if it is not a plain literal
    at: tuple


class Tokens:
    def __init__(self, text: str, namespaces: set = frozenset(), file: int = 0):
        self.namespaces = namespaces  # of the files read together
        found = [m for m in TOKEN.finditer(text) if not m[1]]
        self.items = [m[2] or m[4] for m in found]
        self.offsets = [m.start() for m in found]
        self.lines = [m.start() for m in re.finditer("\n", text)]
        self.file = file
        self.at = 0

    def place(self) -> tuple[int, int]:
        """The file and the line of the token just taken."""
        return self.file, bisect.bisect_left(self.lines, self.offsets[self.at - 1]) + 1

    def peek(self) -> str:
        return self.items[self.at] if self.at < len(self.items) else ""

    def take(self, expected: str | None = None) -> str:
        token = self.peek()
        if not token or expected not in (None, token):
            raise Unreadable(f"expected {expected or 'more'}, found {token or 'the end of the file'}")
        self.at += 1
        return token

    def accept(self, token: str) -> bool:
        if self.peek() != token:
            return False
        self.at += 1
        return True

    def block(self) -> list[str]:
        """The tokens up to the bracket that closes the one just taken."""
        start, depth = self.at, 1
        while depth:
            token = self.take()
            depth += (token in ("(", "[", "{")) - (token in (")", "]", "}"))
        return self.items[start : self.at - 1]

    def value(self):
        """Skip the default of a field, up to a comma, the end or the next field, which may only be on a new line."""
        while self.peek() not in (",", "}", "pub", "priv") and self.items[self.at + 1 : self.at + 2] != [":"]:
            if self.take() in ("(", "[", "{"):
                self.block()

    def arguments(self) -> list[tuple[str, Type]]:
        """(mode, type) of each, up to the closing parenthesis."""
        args = []
        while not self.accept(")"):
            args.append((self.take() if self.peek() in ("mut", "move") else "", self.type()))
            self.accept(",")
        return args

    def type(self) -> Type:
        token = self.take()
        if token == "[":
            element, length = self.type(), None
            if self.accept(";"):
                number = re.fullmatch(r"(\d+)(?:[iu](?:8|16|32|64))?", self.peek().replace("_", ""))
                if not number:
                    raise Unreadable(f"array length {self.peek()}")
                length = int(number[1])
                self.take()
            self.take("]")
            return Type("[]", (element,), length)
        if token == "(":
            args = [a for _, a in self.arguments()]
            if self.accept("->"):  # a Blood closure, which crosses to C in its own way
                return Type("closure", tuple(args), self.type())
            if args:
                raise Unreadable("tuple")
            return Type("()")
        if token == "fn":
            self.take("(")
            args = self.arguments()
            return Type("fn", tuple(args), self.type() if self.accept("->") else None)
        if token.isdigit():  # a lane count, as in simd<f32, 4>
            return Type(token)
        if not re.fullmatch(r"(r#)?[A-Za-z_][\w.]*", token) or token in ("mut", "view", "move"):
            raise Unreadable(f"type starting with {token}")
        args = []
        if self.accept("<"):
            while not self.accept(">"):
                args.append(self.type())
                self.accept(",")
        name = token.removeprefix("std.ffi.")
        space = name.rpartition(".")[0]  # `gui.Rect` is not our `Rect` unless a file is in `gui`
        if not space or any(f".{n}".endswith(f".{space}") for n in self.namespaces):
            name = unqualified(name)
        return Type(name, tuple(args))


def unqualified(name: str) -> str:
    """`ui.engine.Rect` is the struct `Rect` of another namespace, but `other.i32` is not `i32`."""
    last = name.rsplit(".")[-1].removeprefix("r#")
    return name if BUILTIN.fullmatch(last) else last


def quoted(token: str) -> str | None:
    """The text of a string literal, plain or raw."""
    m = re.fullmatch(r'(?:r(\#*))?"(.*)"(?(1)\1)', token, re.S)
    return m[2] if m else None


def function(t: Tokens, service: str, symbol: str) -> Function:
    name = t.take().removeprefix("r#")
    f = Function(f"{service}.{name}", symbol or name, [], None, by_attribute=bool(symbol))
    try:
        t.take("(")
        while not t.accept(")"):
            flat = False
            while t.peek().startswith("@"):
                flat |= t.take() == "@ptr"
            if t.accept("."):
                t.take("."), t.take(".")
                f.fixed = len(f.params)
            mode = t.take() if t.peek() in ("mut", "move") else ""
            parameter = t.take().removeprefix("r#")
            t.take(":")
            f.params.append(Param(parameter, mode, flat, t.type()))
            if not t.accept(","):
                t.take(")")
                break
        if t.accept("->"):
            f.result = t.type()
    except Unreadable as e:
        f.problem = f"could not read the declaration: {e}"
    # What follows: effects, then the symbol. It ends where the next declaration starts.
    while t.peek() not in ("", "fn", "pub", "priv", "}") and not t.peek().startswith("@"):
        token = t.take()
        f.fails |= token == "fails"
        if token == "=" and quoted(t.peek()) is not None:
            f.symbol, f.by_attribute = quoted(t.take()), False
        elif token in ("{", "(", "["):
            t.block()
    return f


INDIRECT = "@indirect calls a function pointer, not a symbol"


def off_linux(inside: list[str]) -> bool:
    """Whether `@target(...)` leaves Linux out."""
    systems = [inside[i + 2] for i, x in enumerate(inside[:-2]) if x == "os"]
    return bool(systems) and '"linux"' not in systems


def service(t: Tokens, name: str) -> list[Function]:
    found, symbol, off, problem = [], "", False, ""
    while not t.accept("}"):
        token = t.take()
        if token == "fn":
            at = t.place()
            f = function(t, name, symbol)
            f.at = at
            f.problem = problem or f.problem
            found += [] if off else [f]
            symbol, off, problem = "", False, ""
        elif token == "@indirect":
            problem = INDIRECT
        elif token.startswith("@") and t.accept("("):
            inside = t.block()
            if token.startswith("@objc"):
                problem = "Objective-C, which is not compared"
            if token == "@c_symbol":
                symbol = quoted(inside[0]) if len(inside) == 1 else None
                if symbol is None:
                    raise Unreadable("@c_symbol without a name in quotes")
                problem = "@c_symbol takes the address of the symbol, and does not call it"
            off |= token == "@target" and off_linux(inside)
    return found


def struct(t: Tokens, name: str, layout: str) -> Struct:
    s = Struct(name, layout, [])
    if t.accept("<"):
        s.problem = "generic struct"
        while t.take() != ">":
            pass
    if not t.accept("{"):
        s.problem = "not a struct with named fields"
        return s
    body = Tokens("", t.namespaces)
    body.items = [*t.block(), "}"]
    try:
        while not body.accept("}"):
            while body.peek() in ("pub", "priv"):
                body.take()
            field = body.take().removeprefix("r#")
            body.take(":")
            s.fields.append((field, body.type()))
            if body.accept("="):
                body.value()
            body.accept(",")
    except Unreadable as e:
        s.problem = f"could not read the fields: {e}"
    return s


def read(texts: list[str]) -> tuple[list[Function], dict[str, Struct]]:
    functions, structs = [], {}
    spaces = {b for x in texts for a, b in itertools.pairwise(Tokens(x).items) if a == "namespace"}
    for i, text in enumerate(texts):
        t = Tokens(text, spaces, i)
        try:
            declarations(t, functions, structs)
        except Unreadable as e:
            e.at = t.place()
            raise
    return functions, structs


def declarations(t: Tokens, functions: list[Function], structs: dict[str, Struct]):
    layout, seen = "", set()  # the attributes of the declaration that follows them
    while t.peek():
        token = t.take()
        if token.startswith("@"):
            inside = t.block() if t.accept("(") else []
            if token == "@repr":  # "C , align ( 16 )" is not plain C
                layout = " ".join(inside).removesuffix(" , nopad")
            else:
                seen.add("off" if token == "@target" and off_linux(inside) else token)
            continue
        if token in ("pub", "priv", "linear", "shareable"):
            if t.accept("("):
                t.block()
            continue
        if token == "extern" and t.accept("service"):
            name = t.take()
            t.take("{")
            found = service(t, name)
            for f in found:
                f.problem = INDIRECT if "@indirect" in seen else f.problem
            functions += [] if "off" in seen else found
        elif token == "struct" and re.fullmatch(r"[A-Za-z_r][\w.#]*", t.peek()):
            at = t.place()
            s = struct(t, unqualified(t.take()), layout)
            s.at = at
            if "@align" in seen:
                s.problem = "@align changes its layout"
            if "off" not in seen:
                if structs.get(s.name, s) != s:
                    s.problem = "declared more than once, with differences"
                structs[s.name] = s
        layout, seen = "", set()


NUMBER = re.compile(
    r"(-?)(0x[\da-f_]+|0b[01_]+|\d[\d_]*(\.\d[\d_]*)?(e[-+]?\d+)?)(?:[iu](?:8|16|32|64)|f32|f64)?", re.I
)


ESCAPE = re.compile(r"\\x([\da-f]{2})|\\u\{([\da-f]+)\}|\\(.)|\$(.)", re.I | re.S)
PLAIN = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", '"': '"', "\\": "\\", "'": "'"}


def literal(tokens: list[str]) -> int | float | str | None:
    text = "".join(tokens)
    if text in ("true", "false"):
        return int(text == "true")
    if number := NUMBER.fullmatch(text):
        digits = number[2].replace("_", "")
        decimal = not digits.lower().startswith(("0x", "0b")) and (number[3] or number[4])
        return (-1 if number[1] else 1) * (float(digits) if decimal else int(digits, 0 if digits[:1] == "0" else 10))
    if bits := re.fullmatch(r"std\.f(32|64)\.from_bits\(0x([\da-f_]+)(?:u32|u64)?\)", text):  # as `generate` writes it
        size = int(bits[1]) // 8
        return struct_.unpack({4: "<f", 8: "<d"}[size], int(bits[2].replace("_", ""), 16).to_bytes(size, "little"))[0]
    if len(tokens) != 1 or (inside := quoted(text)) is None or text.startswith("r"):
        return inside if len(tokens) == 1 else None
    escapes = list(ESCAPE.finditer(inside))
    if any(m[3] and m[3] not in PLAIN or m[4] and m[4] != "$" for m in escapes):  # `${...}` is an expression
        return None
    return ESCAPE.sub(lambda m: chr(int(m[1] or m[2], 16)) if m[1] or m[2] else PLAIN[m[3]] if m[3] else "$", inside)


def constants(texts: list[str]) -> list[Constant]:
    """The `const NAME: TYPE = VALUE` that are not inside a function."""
    found = []
    for i, text in enumerate(texts):
        t, off, depth = Tokens(text, file=i), False, 0
        while t.peek():
            token = t.take()
            depth += (token in ("(", "[", "{")) - (token in (")", "]", "}"))
            if depth or token in (")", "]", "}", "pub", "priv"):
                off |= token == "os" and off_linux(t.items[t.at - 1 : t.at + 2])  # in `@target(os: "macos")`
            elif token == "const":
                with contextlib.suppress(Unreadable):  # of a type that no constant of C has, such as a tuple
                    constant(t, text, found, off)
                off = False
            elif not token.startswith("@"):
                off = False
    return found


def constant(t: Tokens, text: str, found: list[Constant], off: bool):
    start = t.at
    try:
        at, name = t.place(), t.take().removeprefix("r#")
        kind = t.type().name if t.accept(":") else ""
        if t.accept("=") and t.peek() and not off:
            end = text.find("\n", t.offsets[t.at])
            stop = bisect.bisect_left(t.offsets, end) if end >= 0 else len(t.items)
            found.append(Constant(name, kind, literal(t.items[t.at : stop]), at))
    finally:
        t.at = start  # so that the brackets are counted
