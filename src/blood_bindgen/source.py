"""Read the `extern service` and `struct` declarations of Blood files that we did not generate."""

import re
from dataclasses import dataclass

TOKEN = re.compile(r'(//[^\n]*)|("(?:\\.|[^"\\\n])*")|(->|r#\w+|@?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*|\d\w*|\S)')
OPEN, CLOSE = "([{<", ")]}>"


class Unreadable(Exception):
    pass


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


@dataclass
class Struct:
    name: str
    repr: str  # "C", "transparent" or ""
    fields: list
    problem: str = ""


class Tokens:
    def __init__(self, text: str):
        self.items = [m[2] or m[3] for m in TOKEN.finditer(text) if not m[1]]
        self.at = 0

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

    def type(self, lengths: dict) -> Type:
        token = self.take()
        if token == "[":
            element, length = self.type(lengths), None
            if self.accept(";"):
                text = self.take()
                text = lengths.get(text, text).replace("_", "")
                number = re.fullmatch(r"(\d+)(?:[iu](?:8|16|32|64))?", text)
                if not number:
                    raise Unreadable(f"array length {text}")
                length = int(number[1])
            self.take("]")
            return Type("[]", (element,), length)
        if token == "(":
            args = []
            while not self.accept(")"):
                self.accept("move")
                args.append(self.type(lengths))
                self.accept(",")
            if self.accept("->"):  # a Blood closure, which crosses to C in its own way
                return Type("closure", tuple(args), self.type(lengths))
            if args:
                raise Unreadable("tuple")
            return Type("()")
        if token == "fn":
            self.take("(")
            args = []
            while not self.accept(")"):
                mode = self.take() if self.peek() in ("mut", "move") else ""
                args.append((mode, self.type(lengths)))
                self.accept(",")
            return Type("fn", tuple(args), self.type(lengths) if self.accept("->") else None)
        if token.isdigit():  # a lane count, as in simd<f32, 4>
            return Type(token)
        if not re.fullmatch(r"(r#)?[A-Za-z_][\w.]*", token) or token in ("mut", "view", "move"):
            raise Unreadable(f"type starting with {token}")
        args = []
        if self.accept("<"):
            while not self.accept(">"):
                args.append(self.type(lengths))
                self.accept(",")
        # `ui.engine.Rect` is the struct `Rect` of another namespace.
        return Type(token.removeprefix("std.ffi.").rsplit(".")[-1], tuple(args))


def function(t: Tokens, service: str, symbol: str, lengths: dict) -> Function:
    name = t.take().removeprefix("r#")
    f = Function(f"{service}.{name}", symbol or name, [], None, by_attribute=bool(symbol))
    try:
        t.take("(")
        while not t.accept(")"):
            flat = False
            while t.peek().startswith("@"):
                flat |= t.take() == "@ptr"
            mode = t.take() if t.peek() in ("mut", "move") else ""
            parameter = t.take().removeprefix("r#")
            t.take(":")
            f.params.append(Param(parameter, mode, flat, t.type(lengths)))
            if not t.accept(","):
                t.take(")")
                break
        if t.accept("->"):
            f.result = t.type(lengths)
    except Unreadable as e:
        f.problem = f"could not read the declaration: {e}"
    # What follows: effects, then the symbol. It ends where the next declaration starts.
    while t.peek() not in ("", "fn", "pub", "priv", "}") and not t.peek().startswith("@"):
        token = t.take()
        if token == "=" and t.peek().startswith('"'):
            f.symbol, f.by_attribute = t.take()[1:-1], False
        elif token in ("{", "(", "["):
            t.block()
    return f


def service(t: Tokens, name: str, lengths: dict) -> list[Function]:
    found, symbol = [], ""
    while not t.accept("}"):
        token = t.take()
        if token == "fn":
            found.append(function(t, name, symbol, lengths))
            symbol = ""
        elif token.startswith("@") and t.accept("("):
            inside = t.block()
            if token == "@c_symbol":
                symbol = inside[0][1:-1]
    return found


def struct(t: Tokens, name: str, layout: str, lengths: dict) -> Struct:
    s = Struct(name, layout, [])
    if t.accept("<"):
        s.problem = "generic struct"
        while t.take() != ">":
            pass
    if not t.accept("{"):
        s.problem = "not a struct with named fields"
        return s
    body = Tokens("")
    body.items = [*t.block(), "}"]
    try:
        while not body.accept("}"):
            while body.peek() in ("pub", "priv"):
                body.take()
            field = body.take().removeprefix("r#")
            body.take(":")
            s.fields.append((field, body.type(lengths)))
            body.accept(",")
    except Unreadable as e:
        s.problem = f"could not read the fields: {e}"
    return s


def read(texts: list[str]) -> tuple[list[Function], dict[str, Struct]]:
    functions, structs, layout = [], {}, ""
    lengths = {m[1]: m[2] for text in texts for m in re.finditer(r"\bconst (\w+)\s*:\s*\w+\s*=\s*(\d\w*)", text)}
    for text in texts:
        t = Tokens(text)
        while t.peek():
            token = t.take()
            if token == "@repr" and t.accept("("):
                layout = " ".join(t.block())  # "C , align ( 16 )" is not plain C
                continue
            elif token.startswith("@") and t.accept("("):
                t.block()
                continue
            elif token in ("pub", "priv", "linear"):
                continue
            elif token == "extern" and t.accept("service"):
                name = t.take()
                t.take("{")
                functions += service(t, name, lengths)
            elif token == "struct" and re.fullmatch(r"[A-Za-z_]\w*", t.peek()):
                s = struct(t, t.take(), layout, lengths)
                if structs.get(s.name, s) != s:
                    s.problem = "declared more than once, with differences"
                structs[s.name] = s
            layout = ""  # an attribute only belongs to the declaration that follows it
    return functions, structs
