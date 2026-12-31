"""Read the `extern service` and `struct` declarations of Blood files that we did not generate."""

import bisect
import collections
import contextlib
import itertools
import math
import re
import struct as struct_
import sys
from dataclasses import dataclass, field
from fractions import Fraction

TOKEN = re.compile(
    r"""(//[^\r\n]*)"""
    r"""|r(?P<pounds>\#*)"[\s\S]*?"(?P=pounds)|'(?:\\.[^'\n]*|[^'\\\n])'"""
    r"""|->|@?(?:r\#)?[A-Za-z_]\w*(?:\.(?:r\#)?[A-Za-z_]\w*)*|\d\w*|\S"""
)
# Names with a meaning of their own here: a struct of the file with one of them goes by its full name.
BUILTIN = re.compile(r"[iu](8|16|32|64)|f32|f64|bool|C(Long|Size|Ssize|Off|ULong|Str|Fn)|(Mut)?Ptr|Option|Ctx")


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
    private: bool = False  # a field is `priv`, as in every handle that Blood passes by value in an Option


@dataclass
class Enum:
    name: str
    repr: str  # e.g. "i32", "u8", "C", or ""
    variants: list[tuple[str, int]]
    problem: str = ""
    at: tuple = field(default=(), compare=False)


@dataclass
class Constant:
    name: str
    type: str  # "" if Blood infers it
    value: int | float | str | bytes | None  # None if it is not a plain literal
    at: tuple


def lex(text: str, at: int = 0, depth: float = math.inf):
    """(start, end) of every token but comments, up to the `}` that ends `depth` blocks."""
    while depth and (m := TOKEN.search(text, at)):
        at = string_end(text, m.start()) if m[0] == '"' else m.end()
        depth += (m[0] == "{") - (m[0] == "}")
        if not m[1]:
            yield m.start(), at


def string_end(text: str, start: int) -> int:
    """The end of a string literal: a `${...}` in it holds code, which may hold more strings."""
    quote = '"""' if text.startswith('"""', start) else '"'
    stop = quote if text[start - 1 : start] == "b" else rf"{quote}|\$\{{"
    piece, at = re.compile(rf"(?:\\.|\$\$|(?!{stop})[^\\])*+({stop})", re.S), start + len(quote)
    while m := piece.match(text, at):
        at = m.end()
        if m[1] == quote:
            return at
        at = max((end for _, end in lex(text, at, 1)), default=at)
    return len(text)


def _array_length(token: str) -> int:
    number = re.fullmatch(
        r"(0[xX][\da-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|\d[\d_]*)(?:[iu](?:8|16|32|64))?",
        token,
    )
    digits = number[1].replace("_", "") if number else ""
    base = {"0x": 16, "0o": 8, "0b": 2}.get(digits[:2].lower(), 10)
    body = digits[2:] if base != 10 else digits
    if not number or not body or len(body) > {2: 64, 8: 22, 10: 20, 16: 16}[base]:
        raise Unreadable(f"array length {token}")
    return int(body, base)


class Tokens:
    def __init__(self, text: str, labels: dict | None = None, file: int = 0, space: str = ""):
        self.labels = labels or {}  # of the files read together
        self.space = space  # the namespace, with a dot in front
        found = list(lex(text))
        self.items = [text[start:end] for start, end in found]
        self.offsets = [start for start, _ in found]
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
        """The tokens up to the bracket that closes the one just taken, without a comma at the end."""
        start, depth = self.at, 1
        while depth:
            token = self.take()
            depth += (token in ("(", "[", "{")) - (token in (")", "]", "}"))
        return self.items[start : self.at - 1 - (self.items[self.at - 2] == ",")]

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
                length = _array_length(self.peek())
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
        name = token.replace("r#", "")
        near, far = f"{self.space}.{name}", f".{name}"  # Blood looks in the namespace, and then from the root
        if near in self.labels or far in self.labels:
            return Type(self.labels.get(near) or self.labels[far], tuple(args))
        name = name.removeprefix("std.ffi.")  # or a type of a file that was not given
        return Type(rootless(near) if name in self.labels else name, tuple(args))


def last(name: str) -> str:
    return name.rpartition(".")[2]


def rootless(full: str) -> str:
    """`a.Rect` for `.a.Rect`, but `.Rect` stays, so that it is no other `Rect`."""
    return full[1:] if "." in full[1:] else full


def labels(texts: list[str]) -> dict[str, str]:
    """`.a.Rect` -> `Rect`, or `a.Rect` if another namespace has a `Rect` too. Each result is a key as well."""
    found = {}
    for text in texts:
        space = ""
        for kind, name in itertools.pairwise(Tokens(text).items):
            if kind == "namespace":
                space = f".{name}".replace("r#", "")
            elif kind in ("struct", "enum", "type"):
                found[f"{space}.{name}".replace("r#", "")] = last(name.replace("r#", ""))
    count = collections.Counter(found.values())
    found = {f: rootless(f) if count[x] > 1 or BUILTIN.fullmatch(x) else x for f, x in found.items()}
    return found | {x: x for x in found.values()}


def quoted(token: str) -> str | None:
    """The text of a string literal, plain or raw, but not of a `\"""` block."""
    m = re.fullmatch(r'(?!""")(?:r(\#*))?"(.*)"(?(1)\1)', token, re.S)
    return m[2] if m else None


def function(t: Tokens, service: str, symbol: str) -> Function:
    name = t.take().removeprefix("r#")
    f = Function(f"{service}.{name}", symbol or name, [], None, by_attribute=bool(symbol))
    try:
        t.take("(")
        while not t.accept(")"):
            flat = False
            if t.accept("."):
                t.take("."), t.take(".")
                f.fixed = len(f.params)
            while t.peek().startswith("@"):
                flat |= t.take() == "@ptr"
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
        if token == "=":
            f.symbol, f.by_attribute = quoted(t.take()) or "", False
        elif token in ("{", "(", "["):
            t.block()
    return f


INDIRECT = "@indirect calls a function pointer, not a symbol"


def off_system(inside: list[str]) -> bool:
    """Whether `@target(...)` leaves out the system whose C headers we read."""
    systems = [quoted(inside[i + 2]) for i, x in enumerate(inside[:-2]) if x == "os"]
    return bool(systems) and ("macos" if sys.platform == "darwin" else "linux") not in systems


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
            off |= token == "@target" and off_system(inside)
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
    body = Tokens("", t.labels, space=t.space)
    body.items = [*t.block(), "}"]
    try:
        while not body.accept("}"):
            while body.peek() in ("pub", "priv"):
                s.private |= body.take() == "priv"
            field = body.take().removeprefix("r#")
            body.take(":")
            s.fields.append((field, body.type()))
            if body.accept("="):
                body.value()
            body.accept(",")
    except Unreadable as e:
        s.problem = f"could not read the fields: {e}"
    return s


def enum(t: Tokens, name: str, layout: str) -> Enum:
    e = Enum(name, layout, [])
    if t.accept("<"):
        e.problem = "generic enum"
        while t.take() != ">":
            pass
    if not t.accept("{"):
        e.problem = "not an enum with variants"
        return e
    body = Tokens("", t.labels, space=t.space)
    body.items = [*t.block(), "}"]
    next_value = 0
    try:
        while not body.accept("}"):
            while body.peek().startswith("@"):
                body.take()
                if body.accept("("):
                    body.block()
            variant = body.take().removeprefix("r#")
            if body.peek() in ("(", "{"):
                e.problem = "enum has payload variants"
                return e
            if body.accept("="):
                expr = []
                while body.peek() not in (",", "}", ""):
                    tok = body.take()
                    expr.append(tok)
                    if tok in ("(", "[", "{"):
                        expr.extend(body.block())
                        expr.append({"(": ")", "[": "]", "{": "}"}[tok])
                val = literal(expr)
                if val is None or not isinstance(val, int) or "".join(expr) in ("true", "false"):
                    e.problem = f"variant {variant} has a non-literal discriminant"
                    return e
                value = val
            else:
                value = next_value
            e.variants.append((variant, value))
            next_value = value + 1
            body.accept(",")
    except Unreadable as exc:
        e.problem = f"could not read the variants: {exc}"
    return e


def read(texts: list[str]) -> tuple[list[Function], dict[str, Struct], dict[str, Enum]]:
    functions, structs, enums = [], {}, {}
    names = labels(texts)
    for i, text in enumerate(texts):
        t = Tokens(text, names, i)
        try:
            declarations(t, functions, structs, enums)
        except Unreadable as e:
            e.at = t.place()
            raise
    return functions, structs, enums


def declarations(t: Tokens, functions: list[Function], structs: dict[str, Struct], enums: dict[str, Enum]):
    layout, seen = "", set()  # the attributes of the declaration that follows them
    while t.peek():
        token = t.take()
        if token.startswith("@"):
            inside = t.block() if t.accept("(") else []
            if token == "@repr":  # "C , align ( 16 )" is not plain C
                layout = " ".join(inside).removesuffix(" , nopad")
            else:
                seen.add("off" if token == "@target" and off_system(inside) else token)
            continue
        if token in ("pub", "priv", "linear", "shareable"):
            if t.accept("("):
                t.block()
            continue
        if token == "namespace":
            t.space = f".{t.take()}".replace("r#", "")
        elif token == "extern" and t.accept("service"):
            name = t.take()
            if t.accept("default"):  # its layer
                t.take()
            t.take("{")
            found = service(t, name)
            for f in found:
                f.problem = INDIRECT if "@indirect" in seen else f.problem
            functions += [] if "off" in seen else found
        elif token == "struct" and re.fullmatch(r"[A-Za-z_r][\w.#]*", t.peek()):
            at = t.place()
            name = f"{t.space}.{t.take()}".replace("r#", "")
            s = struct(t, t.labels.get(name, name), layout)
            s.at = at
            if "@align" in seen:
                s.problem = "@align changes its layout"
            if "off" not in seen:
                if structs.get(s.name, s) != s:
                    s.problem = "declared more than once, with differences"
                structs[s.name] = s
        elif token == "enum" and re.fullmatch(r"[A-Za-z_r][\w.#]*", t.peek()):
            at = t.place()
            name = f"{t.space}.{t.take()}".replace("r#", "")
            e = enum(t, t.labels.get(name, name), layout)
            e.at = at
            if "off" not in seen:
                if enums.get(e.name, e) != e:
                    e.problem = "declared more than once, with differences"
                enums[e.name] = e
        layout, seen = "", set()


NUMBER = re.compile(
    r"([-+]?)(0x[\da-f_]+(\.[\da-f_]*)?p[-+]?\d+|0x[\da-f_]+|0o[0-7_]+|0b[01_]+|\d[\d_]*(\.\d[\d_]*)?(e[-+]?\d[\d_]*)?)"
    r"(?:[iu](?:8|16|32|64|size)|f32|f64)?",
    re.I,
)


ESCAPE = re.compile(r"\\x([\da-f]{2})|\\u\{([\da-f]+)\}|\\(.)|\$(.)", re.I | re.S)
PLAIN = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", '"': '"', "\\": "\\", "'": "'"}


_INT_TYPES: dict[str, tuple[int, bool]] = {
    "i8": (8, True),
    "u8": (8, False),
    "i16": (16, True),
    "u16": (16, False),
    "i32": (32, True),
    "u32": (32, False),
    "i64": (64, True),
    "u64": (64, False),
    "isize": (struct_.calcsize("n") * 8, True),
    "usize": (struct_.calcsize("N") * 8, False),
}

_STD_INT_CONST = re.compile(r"std\s*\.\s*(i8|i16|i32|i64|isize|u8|u16|u32|u64|usize)\s*\.\s*(MIN|MAX)\b")
_STD_FLOAT_CONST = re.compile(
    r"(?:std\s*\.\s*)?(f32|f64)\s*\.\s*"
    r"(MIN_POSITIVE|NEG_INFINITY|INFINITY|EPSILON|MAX|MIN|TAU|PI|E|NAN)\b"
)
_F32 = lambda val: struct_.unpack("<f", struct_.pack("<f", val))[0]  # noqa: E731
_STD_FLOATS: dict[tuple[str, str], float] = {
    ("f64", "PI"): math.pi,
    ("f64", "E"): math.e,
    ("f64", "TAU"): math.tau,
    ("f64", "MAX"): sys.float_info.max,
    ("f64", "MIN"): -sys.float_info.max,
    ("f64", "MIN_POSITIVE"): sys.float_info.min,
    ("f64", "EPSILON"): sys.float_info.epsilon,
    ("f32", "PI"): _F32(math.pi),
    ("f32", "E"): _F32(math.e),
    ("f32", "TAU"): _F32(math.tau),
    ("f32", "MAX"): 3.4028234663852886e38,
    ("f32", "MIN"): -3.4028234663852886e38,
    ("f32", "MIN_POSITIVE"): 2.0**-126,
    ("f32", "EPSILON"): 2.0**-23,
}
_STD_SPECIAL_FLOATS = {
    ("f32", "INFINITY"): "(1.0f32/0.0f32)",
    ("f32", "NEG_INFINITY"): "(-1.0f32/0.0f32)",
    ("f32", "NAN"): "(0.0f32/0.0f32)",
    ("f64", "INFINITY"): "(1.0f64/0.0f64)",
    ("f64", "NEG_INFINITY"): "(-1.0f64/0.0f64)",
    ("f64", "NAN"): "(0.0f64/0.0f64)",
}


def _replace_std_constants(text: str) -> str:
    """Replace `std.<type>.<CONST>` tokens with typed numeric literals before constant evaluation."""

    def int_const(m: re.Match) -> str:
        ty, name = m[1], m[2]
        bits, signed = _INT_TYPES[ty]
        lo = -(1 << (bits - 1)) if signed else 0
        hi = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
        return f"{lo if name == 'MIN' else hi}{ty}"

    def float_const(m: re.Match) -> str:
        ty, name = m[1], m[2]
        if (ty, name) in _STD_SPECIAL_FLOATS:
            return _STD_SPECIAL_FLOATS[(ty, name)]
        return f"{_STD_FLOATS[(ty, name)]!r}{ty}"

    text = _STD_INT_CONST.sub(int_const, text)
    return _STD_FLOAT_CONST.sub(float_const, text)


_INT_EXPR_TO_FLOAT_CALL = re.compile(r"\(\s*([^()]+?)\s*\)\s*\.\s*to_(f32|f64)\s*\(\s*\)")
_INT_TO_FLOAT_CALL = re.compile(
    r"(\(?\s*([-+]?\s*(?:0x[\da-fA-F_]+|0o[0-7_]+|0b[01_]+|\d[\d_]*)(?:[iu](?:8|16|32|64|size)))\s*\)?)"
    r"\s*\.\s*to_(f32|f64)\s*\(\s*\)"
)
_FLOAT_EXPR_TO_INT_CALL = re.compile(r"\(\s*([^()]+?)\s*\)\s*\.\s*to_([iu](?:8|16|32|64|size))\s*\(\s*\)")
_FLOAT_TO_INT_CALL = re.compile(
    r"(\(?\s*([-+]?\s*(?:0x[\da-fA-F_]+(?:\.[\da-fA-F_]*)?p[-+]?\d+|"
    r"\d[\d_]*(?:\.\d[\d_]*)?(?:e[-+]?\d[\d_]*)?f(?:32|64)))\s*\)?)"
    r"\s*\.\s*to_([iu](?:8|16|32|64|size))\s*\(\s*\)"
)


def _int_value_to_float_token(val: int, target: str) -> str | None:
    try:
        fval = float(val)
        if target == "f32":
            fval = struct_.unpack("<f", struct_.pack("<f", fval))[0]
        if not math.isfinite(fval):
            return None
    except (struct_.error, OverflowError, ValueError):
        return None
    return f"{fval!r}{target}"


def _replace_int_to_float(text: str) -> str:
    """Rewrite int-to-float conversions (literals or parenthesized int expressions) into typed float literals."""

    def expr_repl(m: re.Match) -> str:
        res = _eval_int_expr_typed(m[1].strip())
        if res is None or res[1] is None:
            return m[0]
        tok = _int_value_to_float_token(res[0], m[2])
        return tok if tok is not None else m[0]

    text = _INT_EXPR_TO_FLOAT_CALL.sub(expr_repl, text)

    def repl(m: re.Match) -> str:
        lit, target = m[2].strip(), m[3]
        lm = re.fullmatch(
            r"([-+]?)\s*(0[xX][\da-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|\d[\d_]*)([iu](?:8|16|32|64|size))", lit
        )
        if not lm:
            return m[0]
        sign, digits, ty = lm[1], lm[2], lm[3]
        base = {"0x": 16, "0o": 8, "0b": 2}.get(digits[:2].lower(), 10)
        try:
            val = int(digits.replace("_", ""), base) * (-1 if sign == "-" else 1)
            bits, signed = _INT_TYPES[ty]
            lo = -(1 << (bits - 1)) if signed else 0
            hi = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
            if not (lo <= val <= hi):
                return m[0]
        except ValueError:
            return m[0]
        tok = _int_value_to_float_token(val, target)
        return tok if tok is not None else m[0]

    return _INT_TO_FLOAT_CALL.sub(repl, text)


def _replace_float_to_int(text: str) -> str:
    """Rewrite `F.to_<int>()` float conversions into typed integer literals."""
    text = _normalize_float_expr(text)

    def to_int(val: float, target: str) -> str | None:
        if not math.isfinite(val):
            return None
        whole = math.trunc(val)
        bits, signed = _INT_TYPES[target]
        lo = -(1 << (bits - 1)) if signed else 0
        hi = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
        return f"{whole}{target}" if lo <= whole <= hi else None

    def expr_repl(m: re.Match) -> str:
        recv = _eval_float_expr_typed(_normalize_float_expr(m[1].strip()))
        if recv is None or recv[1] not in ("f32", "f64"):
            return m[0]
        tok = to_int(recv[0], m[2])
        return tok if tok is not None else m[0]

    text = _FLOAT_EXPR_TO_INT_CALL.sub(expr_repl, text)

    def repl(m: re.Match) -> str:
        lit, target = m[2].strip(), m[3]
        suffix = "f32" if lit.lower().endswith("f32") else "f64" if lit.lower().endswith("f64") else None
        digits = (lit[:-3] if suffix else lit).strip().replace(" ", "").replace("_", "")
        try:
            val = float.fromhex(digits) if "0x" in digits.lower() and "p" in digits.lower() else float(digits)
            if suffix == "f32":
                val = struct_.unpack("<f", struct_.pack("<f", val))[0]
        except (struct_.error, OverflowError, ValueError):
            return m[0]
        tok = to_int(val, target)
        return tok if tok is not None else m[0]

    return _FLOAT_TO_INT_CALL.sub(repl, text)


_PAREN_TO_BITS_CALL = re.compile(r"\(\s*([^()]+?)\s*\)\s*\.\s*to_bits\s*\(\s*\)")
_FLOAT_TO_BITS_CALL = re.compile(
    r"((?:std\.)?f(?:32|64)\.(?:MIN_POSITIVE|NEG_INFINITY|INFINITY|EPSILON|MAX|MIN|TAU|PI|E|NAN)|"
    r"[-+]?(?:0x[\da-fA-F_]+(?:\.[\da-fA-F_]*)?p[-+]?\d+|\d[\d_]*(?:\.\d[\d_]*)?(?:e[-+]?\d[\d_]*)?f(?:32|64)))"
    r"\s*\.\s*to_bits\s*\(\s*\)"
)


def _bits_token(val: float, suffix: str) -> str | None:
    try:
        if suffix == "f32":
            bits = struct_.unpack("<I", struct_.pack("<f", val))[0]
            return f"{bits}u32"
        bits = struct_.unpack("<Q", struct_.pack("<d", val))[0]
        return f"{bits}u64"
    except (struct_.error, OverflowError):
        return None


def _replace_float_to_bits(text: str) -> str:
    """Rewrite `.to_bits()` float expressions into typed unsigned integer literals for int contexts."""
    text = _normalize_float_expr(text)

    def paren_repl(m: re.Match) -> str:
        recv = _eval_float_expr_typed(_normalize_float_expr(m[1].strip()), allow_nonfinite=True)
        if recv is None or recv[1] not in ("f32", "f64"):
            return m[0]
        tok = _bits_token(recv[0], recv[1])
        return tok if tok is not None else m[0]

    text = _PAREN_TO_BITS_CALL.sub(paren_repl, text)

    def repl(m: re.Match) -> str:
        recv = _eval_float_expr_typed(_normalize_float_expr(m[1].strip()), allow_nonfinite=True)
        if recv is None or recv[1] not in ("f32", "f64"):
            return m[0]
        tok = _bits_token(recv[0], recv[1])
        return tok if tok is not None else m[0]

    return _FLOAT_TO_BITS_CALL.sub(repl, text)


_STRUCT_FIELD = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)")
_STRUCT_CTX: dict[str, dict[str, str]] | None = None
_STRUCT_VALUES: dict[str, tuple[dict[str, int | float], dict[str, str]]] = {}


def _parse_struct_literal(
    tokens: list[str], structs: dict[str, dict[str, str]]
) -> tuple[dict[str, int | float], dict[str, str]] | None:
    if len(tokens) < 4 or tokens[0] not in structs or tokens[1] != "{" or tokens[-1] != "}":
        return None
    body = tokens[2:-1]
    parts: list[list[str]] = []
    current: list[str] = []
    depth = 0
    for token in body:
        if token in ("(", "[", "{"):
            depth += 1
        elif token in (")", "]", "}"):
            depth -= 1
        if token == "," and depth == 0:
            parts.append(current)
            current = []
        else:
            current.append(token)
    parts.append(current)
    if any(not part for part in parts):
        return None
    field_types = structs[tokens[0]]
    values: dict[str, int | float] = {}
    types: dict[str, str] = {}
    for part in parts:
        if len(part) < 3 or part[1] != ":" or part[0] not in field_types:
            return None
        name, expr = part[0], part[2:]
        if name in values:
            return None
        ty = field_types[name]
        val = typed(expr, ty)
        if val is None or isinstance(val, (str, bytes)):
            return None
        values[name] = val
        types[name] = ty
    return values, types


def _struct_field_token(value: int | float, ty: str) -> str:
    if ty == "bool":
        return "true" if value else "false"
    return f"{value!r}{ty}"


def _replace_inline_struct_fields(tokens: list[str]) -> list[str]:
    """Resolve literal receivers before joining tokens for the scalar evaluators."""
    if not _STRUCT_CTX or "{" not in tokens:
        return tokens
    out = []
    i = 0
    while i < len(tokens):
        if tokens[i] in _STRUCT_CTX:
            end = _match_brace_block(tokens, i + 1)
            if end is not None and end + 2 < len(tokens) and tokens[end + 1] == ".":
                entry = _parse_struct_literal(tokens[i : end + 1], _STRUCT_CTX)
                field = tokens[end + 2]
                if entry is not None and entry[0].keys() == _STRUCT_CTX[tokens[i]].keys() and field in entry[0]:
                    out.extend(["(", _struct_field_token(entry[0][field], entry[1][field]), ")"])
                    i = end + 3
                    continue
        out.append(tokens[i])
        i += 1
    return out


def _replace_struct_field(text: str) -> str:
    if not _STRUCT_VALUES:
        return text

    def repl(m: re.Match) -> str:
        entry = _STRUCT_VALUES.get(m[1])
        if entry is None or m[2] not in entry[0]:
            return m[0]
        return _struct_field_token(entry[0][m[2]], entry[1][m[2]])

    return _STRUCT_FIELD.sub(repl, text)


_ARRAY_SUFFIX = r"\s*(?:\[\s*([^\[\]]+?)\s*\]|\.\s*len\s*\(\s*\))"
_ARRAY_ACCESS = re.compile(r"(?<![\w.])([A-Za-z_]\w*)" + _ARRAY_SUFFIX)


@dataclass(frozen=True)
class _ConstArray:
    elem_ty: str
    length: int
    # Store a repeated literal once, regardless of the declared length.
    values: list[int | float]


_ARRAY_CTX: dict[str, _ConstArray] | None = None
_STR_CTX: dict[str, str] | None = None


def _split_elements(body: str) -> list[str] | None:
    """Split on top-level commas, allowing an empty array or a trailing comma."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(body):
        depth += (ch in "([{") - (ch in ")]}")
        if ch == "," and depth == 0:
            parts.append(body[start:i])
            start = i + 1
    if depth != 0:
        return None
    if body[start:].strip():
        parts.append(body[start:])
    return parts


def _parse_const_array(decl: Type, items: list[str]) -> _ConstArray | None:
    elem_ty, length = decl.args[0].name, decl.extra
    if length is None or (elem_ty not in _INT_TYPES and elem_ty not in ("f32", "f64")):
        return None
    if not items or items[0] != "[" or items[-1] != "]":
        return None
    body = items[1:-1]
    if len(body) >= 3 and body[-2] == ";":
        # Joining the tokens of a float must not turn two literals into one.
        literal = "".join(body[:-2])
        if not NUMBER.fullmatch(literal) or Tokens(literal).items != body[:-2]:
            return None
        try:
            if length == 0 or _array_length(body[-1]) != length:
                return None
        except Unreadable:
            return None
        parts = [body[:-2]]
    else:
        parts = _split_tokens(body, ",")
        if parts is None:
            return None
        if not parts[-1]:
            parts.pop()
        if len(parts) != length:
            return None
    values = []
    for part in parts:
        val = typed(part, elem_ty) if part else None
        if not isinstance(val, (int, float)):
            return None
        values.append(val)
    return _ConstArray(elem_ty, length, values)


def _string_value(token: str) -> str | None:
    """The text of a string literal, as `literal` reads it, or None if it holds an expression."""
    inside = quoted(token)
    if inside is None:
        return None
    if token.startswith("r"):
        return inside
    escapes = list(ESCAPE.finditer(inside))
    if any(m[3] and m[3] not in PLAIN or m[4] and m[4] != "$" for m in escapes):
        return None
    try:
        return ESCAPE.sub(
            lambda m: chr(int(m[1] or m[2], 16)) if m[1] or m[2] else PLAIN[m[3]] if m[3] else "$",
            inside,
        )
    except ValueError:  # an escape past the last code point, like \u{110000}
        return None


_LEN_SUFFIX = re.compile(r"\s*\.\s*len\s*\(\s*\)")
_RAW_STRING = re.compile(r"r(#*)\"")


def _replace_string_len(text: str) -> str:
    """Replace `"abc".len()` and `NAME.len()` for a `const NAME: str` with the byte length as u64.

    Other methods, unknown names and strings with `${...}` in them are left alone,
    so they stay unchecked. A string that is not replaced is copied whole, so
    `.len()` written inside a string is never mistaken for a call.
    """
    out, i, n = [], 0, len(text)
    while i < n:
        start, value = i, None
        raw = _RAW_STRING.match(text, i) if text[i] == "r" else None
        if raw and not (i and (text[i - 1].isalnum() or text[i - 1] in "._")):
            close = text.find('"' + raw[1], raw.end())
            end = n if close < 0 else close + 1 + len(raw[1])
            value = _string_value(text[i:end])
        elif text[i] == '"':
            end = string_end(text, i)
            # A byte string `b"..."` is not a `str`, so its `.len()` stays unchecked.
            if not (i and (text[i - 1].isalnum() or text[i - 1] in "._")):
                value = _string_value(text[i:end])
        elif text[i].isalpha() or text[i] == "_":
            name = re.match(r"[^\W\d]\w*", text[i:])
            end = i + len(name[0])
            if _STR_CTX is not None and not (i and text[i - 1] == "."):
                value = _STR_CTX.get(name[0])
        else:
            out.append(text[i])
            i += 1
            continue
        suffix = _LEN_SUFFIX.match(text, end)
        if suffix and isinstance(value, str):
            try:
                out.append(f"{len(value.encode())}u64")
            except UnicodeEncodeError:  # a lone surrogate from \u{...} has no bytes
                out.append(text[start : suffix.end()])
            i = suffix.end()
        else:
            out.append(text[start:end])
            i = end
    return "".join(out)


def _replace_array_access(text: str) -> str:
    if _ARRAY_CTX is None:
        return text

    def repl(m: re.Match) -> str:
        name, idx_text = m[1], m[2]
        entry = _ARRAY_CTX.get(name)
        if entry is None:
            return m[0]
        if idx_text is None:
            return f"{entry.length}u64"
        idx = _eval_int_expr_typed(idx_text.strip())
        if idx is None or not (0 <= idx[0] < entry.length):
            return m[0]
        value = entry.values[0 if len(entry.values) == 1 else idx[0]]
        literal = f"{value!r}{entry.elem_ty}"
        # Keep a leading minus outside a method call on the indexed value.
        return f"({literal})" if text[m.end() :].lstrip().startswith(".") else literal

    return _ARRAY_ACCESS.sub(repl, text)


_INLINE_ARRAY_ACCESS = re.compile(r"\[([^\[\]]*)\]" + _ARRAY_SUFFIX)
_INLINE_TUPLE_INDEX = re.compile(r"\(\s*([^()]*?,[^()]*?)\s*\)\s*\.\s*(\d+)")


def _eval_element(text: str) -> tuple[str, int | float] | None:
    text = text.strip()
    b = _eval_bool_expr(text)
    if b is not None and text in ("true", "false"):
        return "bool", b
    i = _eval_int_expr_typed(text)
    if i is not None and i[1] is not None:
        return i[1], i[0]
    f = _eval_float_expr_typed(text, allow_nonfinite=True)
    if f is not None and f[1] is not None:
        return f[1], f[0]
    return None


def _format_element(ty: str, value: int | float) -> str:
    if ty == "bool":
        return "true" if value else "false"
    if ty in ("f32", "f64"):
        return f"{value!r}{ty}"
    return f"{value}{ty}"


def _replace_inline_access(text: str) -> str:
    def repl(m: re.Match) -> str:
        parts, index_text = _split_elements(m[1]), m[2]
        if parts is None or (index_text is not None and len(parts) < 2):
            return m[0]
        values = []
        for part in parts:
            value = _eval_element(part)
            if value is None or (values and value[0] != values[0][0]):
                return m[0]
            values.append(value)
        if index_text is None:
            return f"{len(values)}u64"
        idx = _eval_int_expr_typed(index_text.strip())
        if idx is None or not (0 <= idx[0] < len(values)):
            return m[0]
        return _format_element(*values[idx[0]])

    text = _INLINE_ARRAY_ACCESS.sub(repl, text)
    return _INLINE_TUPLE_INDEX.sub(repl, text)


_NUM_CALL = re.compile(r"std\s*\.\s*num\s*\.\s*(min|max|clamp)\s*\(\s*([^()]+?)\s*\)")


def _replace_num_calls(text: str) -> str:
    def repl(m: re.Match) -> str:
        name, args_text = m[1], m[2]
        parts = []
        depth, start = 0, 0
        for i, ch in enumerate(args_text):
            depth += (ch in "([{") - (ch in ")]}")
            if ch == "," and depth == 0:
                parts.append(args_text[start:i])
                start = i + 1
        parts.append(args_text[start:])
        expected = 3 if name == "clamp" else 2
        if len(parts) != expected:
            return m[0]
        values = [_eval_element(part) for part in parts]
        if any(value is None for value in values):
            return m[0]
        if any(value[0] != values[0][0] or value[0] == "bool" for value in values if value is not None):
            return m[0]
        ty = values[0][0]
        nums = [value[1] for value in values if value is not None]
        if name == "min":
            result = min(nums[0], nums[1])
        elif name == "max":
            result = max(nums[0], nums[1])
        else:
            if nums[1] > nums[2]:
                return m[0]
            result = max(nums[1], min(nums[2], nums[0]))
        return _format_element(ty, result)

    for _ in range(16):
        replaced = _NUM_CALL.sub(repl, text)
        if replaced == text:
            return text
        text = replaced
    return text


_INT_TOKEN = re.compile(
    r"\s*(<<|>>|[|&^+\-*/%~()]|\.\s*[A-Za-z_]\w*|\b(?:as|true|false)\b|\b(?:[iu](?:8|16|32|64|size))\b"
    r"|(?:0[xX][\da-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|\d[\d_]*)(?:([iu])(8|16|32|64|size))?)"
)


def _wrap_int(val: int, bits: int, signed: bool) -> int:
    wrapped = val & ((1 << bits) - 1)
    if signed and wrapped >= (1 << (bits - 1)):
        wrapped -= 1 << bits
    return wrapped


def _merge_int_type(lhs: str | None, rhs: str | None) -> str | None:
    if lhs is None:
        return rhs
    if rhs is None or lhs == rhs:
        return lhs
    raise ValueError  # conflicting suffixes must not look like an untyped method argument


def _eval_bit_method(val: int, ty: str | None, method: str, count: int | None = None) -> int:
    if ty is None:
        raise ValueError  # untyped receiver has no bit width
    bits, signed = _INT_TYPES[ty]
    lo = -(1 << (bits - 1)) if signed else 0
    hi = (1 << (bits - 1)) if signed else (1 << bits)
    if not (lo <= val < hi):
        raise ValueError  # value out of range for receiver type
    masked = val & ((1 << bits) - 1)
    if method == "leading_zeros":
        return bits - masked.bit_length()
    if method == "trailing_zeros":
        return (masked & -masked).bit_length() - 1 if masked else bits
    if method == "popcount":
        if signed:
            raise ValueError  # Blood only defines .popcount() on unsigned integers
        return masked.bit_count()
    if method == "swap_bytes":
        result = int.from_bytes(masked.to_bytes(bits // 8, "little"), "big")
    elif method == "reverse_bits":
        result = int(f"{masked:0{bits}b}"[::-1], 2)
    else:
        if count is None or not 0 <= count < hi:
            raise ValueError
        shift = (count if method == "rotate_left" else -count) % bits
        result = (masked << shift) | (masked >> (bits - shift))
    return _wrap_int(result, bits, signed)


def _eval_int_expr_typed(text: str) -> tuple[int, str | None] | None:
    """Safely evaluate constant integer expressions with operators, `as` casts, and typed integer methods."""
    text = _replace_string_len(text)
    text = _replace_num_calls(
        _replace_inline_access(
            _replace_struct_field(
                _replace_array_access(_replace_float_to_bits(_replace_float_to_int(_replace_std_constants(text))))
            )
        )
    )
    pos, n = 0, len(text)
    toks: list[tuple[str, int | str | None, str | None]] = []
    while pos < n:
        if text[pos:].isspace():
            break
        m = _INT_TOKEN.match(text, pos)
        if not m:
            return None
        raw = m.group(1)
        pos = m.end()
        if raw in ("<<", ">>", "|", "&", "^", "+", "-", "*", "/", "%", "~", "(", ")", "as"):
            toks.append((raw, None, None))
        elif raw.startswith("."):
            toks.append(("METHOD", raw[1:].lstrip(), None))
        elif raw in ("true", "false"):
            toks.append(("BOOL", int(raw == "true"), None))
        elif raw in _INT_TYPES:
            toks.append(("TYPE", raw, None))
        else:
            signed_ch, width_s = m.group(2), m.group(3)
            digits = re.sub(r"[iu](?:8|16|32|64|size)$", "", raw, flags=re.I).replace("_", "")
            base = {"0x": 16, "0o": 8, "0b": 2}.get(digits[:2].lower(), 10)
            try:
                val = int(digits, base)
            except ValueError:
                return None
            int_type = f"{signed_ch.lower()}{width_s}" if signed_ch and width_s else None
            toks.append(("NUM", val, int_type))
    if not toks:
        return None
    idx = 0

    def peek() -> str | None:
        return toks[idx][0] if idx < len(toks) else None

    def parse_or() -> tuple[int, str | None]:
        val, ty = parse_xor()
        while peek() == "|":
            nonlocal idx
            idx += 1
            rv, rty = parse_xor()
            val, ty = val | rv, _merge_int_type(ty, rty)
        return val, ty

    def parse_xor() -> tuple[int, str | None]:
        val, ty = parse_and()
        while peek() == "^":
            nonlocal idx
            idx += 1
            rv, rty = parse_and()
            val, ty = val ^ rv, _merge_int_type(ty, rty)
        return val, ty

    def parse_and() -> tuple[int, str | None]:
        val, ty = parse_shift()
        while peek() == "&":
            nonlocal idx
            idx += 1
            rv, rty = parse_shift()
            val, ty = val & rv, _merge_int_type(ty, rty)
        return val, ty

    def parse_shift() -> tuple[int, str | None]:
        val, ty = parse_add()
        while peek() in ("<<", ">>"):
            nonlocal idx
            op = toks[idx][0]
            idx += 1
            rv, _ = parse_add()
            if not (0 <= rv < 64):
                raise ValueError  # shift out of range
            val = (val << rv) if op == "<<" else (val >> rv)
        return val, ty

    def parse_add() -> tuple[int, str | None]:
        val, ty = parse_mul()
        while peek() in ("+", "-"):
            nonlocal idx
            op = toks[idx][0]
            idx += 1
            rv, rty = parse_mul()
            val = (val + rv) if op == "+" else (val - rv)
            ty = _merge_int_type(ty, rty)
        return val, ty

    def parse_mul() -> tuple[int, str | None]:
        val, ty = parse_cast()
        while peek() in ("*", "/", "%"):
            nonlocal idx
            op = toks[idx][0]
            idx += 1
            rv, rty = parse_cast()
            if op == "*":
                val = val * rv
            else:
                if rv == 0:
                    raise ValueError  # division by zero
                q = abs(val) // abs(rv)
                if (val < 0) ^ (rv < 0):
                    q = -q
                val = q if op == "/" else val - q * rv
            ty = _merge_int_type(ty, rty)
        return val, ty

    def parse_cast() -> tuple[int, str | None]:
        nonlocal idx
        if peek() == "BOOL":
            val: int = toks[idx][1]  # type: ignore[assignment]
            ty: str | None = None
            idx += 1
            if peek() != "as":
                raise ValueError  # bool requires `as <int>`
        else:
            val, ty = parse_unary()
        while peek() == "as":
            idx += 1
            if peek() != "TYPE":
                raise ValueError  # expected integer type after `as`
            target_ty: str = toks[idx][1]  # type: ignore[assignment]
            bits, signed = _INT_TYPES[target_ty]
            idx += 1
            val = _wrap_int(val, bits, signed)
            ty = target_ty
        return val, ty

    def parse_unary() -> tuple[int, str | None]:
        nonlocal idx
        if peek() == "~":
            idx += 1
            val, ty = parse_unary()
            if ty is not None:
                bits, signed = _INT_TYPES[ty]
                if not signed:
                    return (~val) & ((1 << bits) - 1), ty
            return ~val, ty
        if peek() == "-":
            idx += 1
            # As with floats, the sign belongs to a bare literal, but not to a group.
            if peek() == "NUM":
                val, ty = parse_primary()
                return parse_postfix(-val, ty)
            val, ty = parse_unary()
            return -val, ty
        if peek() == "+":
            idx += 1
            return parse_unary()
        return parse_postfix(*parse_primary())

    def parse_postfix(val: int, ty: str | None) -> tuple[int, str | None]:
        nonlocal idx
        while peek() == "METHOD":
            method: str = toks[idx][1]  # type: ignore[assignment]
            idx += 1
            if peek() != "(":
                raise ValueError  # expected `(` after method name
            idx += 1
            if method in ("abs", "unsigned_abs"):
                if peek() != ")":
                    raise ValueError  # abs() takes no arguments
                idx += 1
                if ty is None:
                    raise ValueError
                bits, signed = _INT_TYPES[ty]
                if not signed:
                    raise ValueError
                if method == "unsigned_abs":
                    if not (-(1 << (bits - 1)) <= val < (1 << (bits - 1))):
                        raise ValueError
                    val = abs(val)
                    ty = "u" + ty[1:]
                else:
                    lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
                    if not (lo < val <= hi):
                        raise ValueError
                    val = abs(val)
            elif method in ("leading_zeros", "trailing_zeros", "popcount", "swap_bytes", "reverse_bits"):
                if peek() != ")":
                    raise ValueError
                idx += 1
                val = _eval_bit_method(val, ty, method)
                if method in ("leading_zeros", "trailing_zeros"):
                    ty = "u32"
            elif method in ("rotate_left", "rotate_right"):
                count, count_ty = parse_or()
                if peek() != ")" or (count_ty is not None and count_ty != ty):
                    raise ValueError
                idx += 1
                val = _eval_bit_method(val, ty, method, count)
            elif method.startswith("to_") and method[3:] in _INT_TYPES:
                if peek() != ")":
                    raise ValueError  # to_<int>() takes no arguments
                idx += 1
                target_ty = method[3:]
                bits, signed = _INT_TYPES[target_ty]
                val = _wrap_int(val, bits, signed)
                ty = target_ty
            elif method == "wrapping_neg":
                if peek() != ")":
                    raise ValueError  # wrapping_neg() takes no arguments
                idx += 1
                if ty is None:
                    raise ValueError
                bits, signed = _INT_TYPES[ty]
                lo = -(1 << (bits - 1)) if signed else 0
                hi = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
                if not (lo <= val <= hi):
                    raise ValueError
                val = _wrap_int(-val, bits, signed)
            elif method in (
                "wrapping_add",
                "wrapping_sub",
                "wrapping_mul",
                "saturating_add",
                "saturating_sub",
                "saturating_mul",
            ):
                arg_val, arg_ty = parse_or()
                if peek() != ")":
                    raise ValueError  # expected `)` after method argument
                idx += 1
                if ty is None or (arg_ty is not None and arg_ty != ty):
                    raise ValueError
                bits, signed = _INT_TYPES[ty]
                lo = -(1 << (bits - 1)) if signed else 0
                hi = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
                if not (lo <= val <= hi) or not (lo <= arg_val <= hi):
                    raise ValueError
                if method == "wrapping_add":
                    val = _wrap_int(val + arg_val, bits, signed)
                elif method == "wrapping_sub":
                    val = _wrap_int(val - arg_val, bits, signed)
                elif method == "wrapping_mul":
                    val = _wrap_int(val * arg_val, bits, signed)
                elif method == "saturating_add":
                    val = max(lo, min(hi, val + arg_val))
                elif method == "saturating_sub":
                    val = max(lo, min(hi, val - arg_val))
                else:
                    val = max(lo, min(hi, val * arg_val))
            else:
                raise ValueError  # unsupported method
        return val, ty

    def parse_primary() -> tuple[int, str | None]:
        nonlocal idx
        t = peek()
        if t == "NUM":
            _, val, ty = toks[idx]
            idx += 1
            return val, ty  # type: ignore[return-value]
        if t == "(":
            idx += 1
            val, ty = parse_or()
            if peek() != ")":
                raise ValueError  # unclosed parenthesis
            idx += 1
            return val, ty
        raise ValueError  # unexpected token

    try:
        result, result_ty = parse_or()
    except ValueError:
        return None
    return (result, result_ty) if idx == len(toks) else None


def _eval_int_expr(text: str) -> int | None:
    res = _eval_int_expr_typed(text)
    return res[0] if res is not None else None


def _parse_number(tokens: list[str]) -> int | float | None:
    sign, lo, hi = 1, 0, len(tokens)
    while lo < hi:
        if tokens[lo] in ("+", "-"):
            if tokens[lo] == "-":
                sign = -sign
            lo += 1
        elif tokens[lo] == "(" and tokens[hi - 1] == ")":
            depth = 0
            for i in range(lo, hi - 1):
                depth += (tokens[i] == "(") - (tokens[i] == ")")
                if depth <= 0:
                    return None
            if depth != 1:
                return None
            lo += 1
            hi -= 1
        else:
            break
    if lo >= hi or not (number := NUMBER.fullmatch("".join(tokens[lo:hi]))):
        return None
    # A substituted negative integer has its minus sign in the same token.
    if number[1] == "-":
        sign = -sign
    digits = number[2].replace("_", "")
    if digits.lower().startswith("0x") and "p" in digits.lower():
        return sign * float.fromhex(digits)
    base = {"0x": 16, "0o": 8, "0b": 2}.get(digits[:2].lower(), 10)  # `010` is ten
    decimal = base == 10 and (number[4] or number[5])
    return sign * (float(digits) if decimal else int(digits, base))


def _split_top_level_cmp(text: str) -> tuple[str, str, str] | None:
    """Split a comparison expression on its single top-level operator, if any."""
    depth, i, n = 0, 0, len(text)
    found: tuple[int, int, str] | None = None
    while i < n:
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0:
            op = None
            if text.startswith(("==", "!=", "<=", ">="), i):
                op = text[i : i + 2]
            elif ch in "<>" and not text.startswith(("<<", ">>"), i):
                op = ch
            if op is not None:
                if found is not None:
                    return None
                found = (i, i + len(op), op)
                i += len(op)
                continue
        i += 1
    if found is None or depth != 0:
        return None
    lo, hi, op = found
    lhs, rhs = text[:lo].strip(), text[hi:].strip()
    if not lhs or not rhs:
        return None
    return lhs, op, rhs


_FLOAT_DOT_WS = re.compile(r"(?<=[\w)])\s*\.\s*(?=\w)")
_FLOAT_EXP_WS = re.compile(
    r"(\b(?:0[xX][\da-fA-F_]+(?:\.[\da-fA-F_]*)?[pP]|\d[\d_]*(?:\.\d[\d_]*)?[eE]))\s*([+-])\s*(\d)"
)
_INT_SUFFIX = re.compile(r"[iu](?:8|16|32|64|size)$", re.I)


def _normalize_float_expr(text: str) -> str:
    """Collapse spaces introduced by token joining in float literals and method chains."""
    return _FLOAT_EXP_WS.sub(r"\1\2\3", _FLOAT_DOT_WS.sub(".", text))


def _eval_bool_expr(text: str) -> int | None:
    """Evaluate logical operators, boolean equality, and integer or typed float comparisons in constant expressions."""
    text = text.strip()
    if not text:
        return None

    def eval_cmp(segment: str) -> bool:
        parts = _split_top_level_cmp(segment)
        if parts is None:
            raise ValueError
        lhs_s, op, rhs_s = parts
        lhs: int | float | None = _eval_int_expr(lhs_s)
        rhs: int | float | None = _eval_int_expr(rhs_s)
        if lhs is None and rhs is None:
            lhs_f = _eval_float_expr_typed(_normalize_float_expr(lhs_s), allow_nonfinite=True)
            rhs_f = _eval_float_expr_typed(_normalize_float_expr(rhs_s), allow_nonfinite=True)
            if lhs_f is not None or rhs_f is not None:
                if lhs_f is None or rhs_f is None or lhs_f[1] is None or lhs_f[1] != rhs_f[1]:
                    raise ValueError
                lhs, rhs = lhs_f[0], rhs_f[0]
            elif op in ("==", "!="):
                lhs, rhs = parse_unary(lhs_s), parse_unary(rhs_s)
        if lhs is None or rhs is None:
            raise ValueError
        if op == "==":
            return lhs == rhs
        if op == "!=":
            return lhs != rhs
        if op == "<":
            return lhs < rhs
        if op == "<=":
            return lhs <= rhs
        if op == ">":
            return lhs > rhs
        return lhs >= rhs

    def split_logical(expr: str, target: str) -> list[str]:
        parts: list[str] = []
        depth, start, i, n = 0, 0, 0, len(expr)
        while i < n:
            ch = expr[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    raise ValueError
            elif depth == 0 and expr.startswith(target, i):
                parts.append(expr[start:i].strip())
                i += len(target)
                start = i
                continue
            i += 1
        if depth != 0:
            raise ValueError
        parts.append(expr[start:].strip())
        return parts

    # Parse every operand before any/all so short-circuiting cannot hide an unsupported expression.
    def parse_or(expr: str) -> bool:
        parts = split_logical(expr, "||")
        if any(not p for p in parts):
            raise ValueError
        return any([parse_and(p) for p in parts])

    def parse_and(expr: str) -> bool:
        parts = split_logical(expr, "&&")
        if any(not p for p in parts):
            raise ValueError
        return all([parse_unary(p) for p in parts])

    def parse_unary(expr: str) -> bool:
        expr = expr.strip()
        if not expr:
            raise ValueError
        if expr.startswith("!") and not expr.startswith("!="):
            return not parse_unary(expr[1:])
        if expr == "true":
            return True
        if expr == "false":
            return False
        if expr.startswith("(") and expr.endswith(")"):
            depth = 0
            wraps_all = True
            for ch in expr[:-1]:
                depth += (ch == "(") - (ch == ")")
                if depth == 0:
                    wraps_all = False
                    break
            if wraps_all:
                return parse_or(expr[1:-1])
        if m := re.fullmatch(r"(.+?)\s*\.\s*(is_finite|is_infinite|is_nan)\s*\(\s*\)", expr):
            recv = _eval_float_expr_typed(_normalize_float_expr(m[1]), allow_nonfinite=True)
            if recv is not None:
                val = recv[0]
                if m[2] == "is_finite":
                    return math.isfinite(val)
                if m[2] == "is_infinite":
                    return math.isinf(val)
                return math.isnan(val)
        return eval_cmp(expr)

    try:
        return int(parse_or(text))
    except ValueError:
        return None


_TRIG_METHODS = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "sinh": math.sinh,
    "cosh": math.cosh,
    "tanh": math.tanh,
}


def _eval_float_expr_typed(text: str, *, allow_nonfinite: bool = False) -> tuple[float, str | None] | None:
    """Safely evaluate float arithmetic and const methods, preserving the literal suffix."""
    text = _replace_num_calls(_replace_int_to_float(_replace_array_access(_replace_std_constants(text))))
    pos, n = 0, len(text)
    toks: list[tuple[str, float | str | None]] = []
    saw_float = False
    expr_suffix: str | None = None
    while pos < n:
        ch = text[pos]
        if ch.isspace():
            pos += 1
            continue
        if ch in "+-*/%(),":
            toks.append((ch, None))
            pos += 1
            continue
        if ch == ".":
            m = re.match(
                r"\.(abs|floor|ceil|round|round_ties_even|trunc|sqrt|cbrt|exp|exp2|expm1|erf|erfc|ln|log2|log10|log1p|"
                r"sin|cos|tan|asin|acos|atan|atan2|sinh|cosh|tanh|"
                r"fract|signum|min|max|minimum|maximum|hypot|copysign|clamp|pow|rem_euclid|lerp|fma|smoothstep|"
                r"to_(?:[iu](?:8|16|32|64|size)|f32|f64))\s*\(",
                text[pos:],
            )
            if m is None:
                return None
            toks.append(("METHOD", m[1]))
            pos += m.end()
            continue
        if m := NUMBER.match(text, pos):
            raw = m.group(0)
            if _INT_SUFFIX.search(raw):
                return None
            raw_lower = raw.lower()
            lit_suffix = "f32" if raw_lower.endswith("f32") else "f64" if raw_lower.endswith("f64") else None
            if lit_suffix is not None:
                if expr_suffix is not None and expr_suffix != lit_suffix:
                    return None
                expr_suffix = lit_suffix
            digits = m[2].replace("_", "")
            is_hex_float = digits.lower().startswith("0x") and "p" in digits.lower()
            is_dec_float = digits[:2].lower() not in ("0x", "0o", "0b") and bool(m[4] or m[5])
            if not (is_hex_float or is_dec_float):
                return None
            saw_float = True
            sign = -1.0 if m[1] == "-" else 1.0
            val = sign * (float.fromhex(digits) if is_hex_float else float(digits))
            toks.append(("FLOAT", val))
            pos = m.end()
            continue
        return None
    if not toks or not saw_float:
        return None

    idx = 0
    converted: str | None = None

    def narrow(val: float) -> float:
        if expr_suffix == "f32":
            if allow_nonfinite and not math.isfinite(val):
                return val
            try:
                val = struct_.unpack("<f", struct_.pack("<f", val))[0]
            except OverflowError:
                if allow_nonfinite:
                    return math.copysign(math.inf, val)
                raise ValueError from None
            except struct_.error:
                raise ValueError from None
        if not allow_nonfinite and not math.isfinite(val):
            raise ValueError
        return val

    def peek() -> str | None:
        return toks[idx][0] if idx < len(toks) else None

    def parse_add() -> float:
        nonlocal idx
        val = parse_mul()
        while peek() in ("+", "-"):
            op = toks[idx][0]
            idx += 1
            rhs = parse_mul()
            val = narrow(val + rhs if op == "+" else val - rhs)
        return val

    def parse_mul() -> float:
        nonlocal idx
        val = parse_unary()
        while peek() in ("*", "/", "%"):
            op = toks[idx][0]
            idx += 1
            rhs = parse_unary()
            if op in ("/", "%"):
                if rhs == 0.0:
                    if not allow_nonfinite:
                        raise ValueError
                    if op == "%" or math.isnan(val) or val == 0.0:
                        val = math.nan
                    else:
                        sign = 1.0 if math.copysign(1.0, rhs) > 0 else -1.0
                        val = math.copysign(math.inf, val) * sign
                elif allow_nonfinite and op == "%" and (math.isnan(val) or math.isnan(rhs) or math.isinf(val)):
                    val = math.nan
                else:
                    val = narrow(val / rhs if op == "/" else math.fmod(val, rhs))
            else:
                val = narrow(val * rhs)
        return val

    def parse_unary() -> float:
        nonlocal idx
        t = peek()
        if t == "+":
            idx += 1
            return parse_unary()
        if t == "-":
            idx += 1
            # Blood folds the minus into a bare literal before calling its methods.
            if peek() != "FLOAT":
                return -parse_unary()
        if peek() == "FLOAT":
            val = narrow(toks[idx][1])  # type: ignore[arg-type]
            idx += 1
            return parse_methods(-val if t == "-" else val)
        if t == "(":
            idx += 1
            val = parse_add()
            if peek() != ")":
                raise ValueError
            idx += 1
            return parse_methods(val)
        raise ValueError

    def round_half_away(val: float) -> float:
        if not math.isfinite(val):
            return val
        mag = abs(val)
        whole = math.trunc(mag)
        return math.copysign(float(whole + (1 if mag - whole >= 0.5 else 0)), val)

    def cbrt_exact(val: float) -> float:
        res = math.cbrt(val)
        if math.isfinite(res):
            rounded = float(round(res))
            if rounded * rounded * rounded == val and math.isclose(res, rounded, rel_tol=1e-15, abs_tol=0.0):
                return math.copysign(abs(rounded), val)
        return res

    def fma_exact(a: float, b: float, c: float) -> float:
        if math.isfinite(a) and math.isfinite(b) and math.isfinite(c):
            return float(Fraction(a) * Fraction(b) + Fraction(c))
        return a * b + c

    def parse_methods(val: float) -> float:
        nonlocal idx, converted
        while peek() == "METHOD":
            name = toks[idx][1]
            idx += 1
            if name.startswith("to_") and (name[3:] in _INT_TYPES or name[3:] in ("f32", "f64")):
                if peek() != ")":
                    raise ValueError  # to_* conversions take no arguments
                idx += 1
                target = name[3:]
                if target in ("f32", "f64"):
                    if not allow_nonfinite and not math.isfinite(val):
                        raise ValueError  # non-finite float conversion stays unchecked
                    if target == "f32":
                        try:
                            val = struct_.unpack("<f", struct_.pack("<f", val))[0]
                        except (struct_.error, OverflowError):
                            raise ValueError from None
                    converted = target
                else:
                    if not math.isfinite(val):
                        raise ValueError  # NaN/inf float-to-int stays unchecked
                    whole = math.trunc(val)
                    bits, signed = _INT_TYPES[target]
                    lo = -(1 << (bits - 1)) if signed else 0
                    hi = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
                    if not (lo <= whole <= hi):
                        raise ValueError  # out of range float-to-int stays unchecked
                    val = whole
                    converted = target
            elif name in ("lerp", "fma", "smoothstep"):
                first = parse_add()
                if peek() != ",":
                    raise ValueError
                idx += 1
                second = parse_add()
                if peek() != ")" or not math.isfinite(first) or not math.isfinite(second):
                    raise ValueError
                idx += 1
                if name == "lerp":
                    val = narrow(val + (first - val) * second)
                elif name == "fma":
                    val = narrow(fma_exact(val, first, second))
                else:
                    if first == val:
                        raise ValueError  # equal edges stay unchecked
                    t = max(0.0, min(1.0, (second - val) / (first - val)))
                    val = narrow(t * t * (3.0 - 2.0 * t))
            elif name == "clamp":
                lo = parse_add()
                if peek() != ",":
                    raise ValueError
                idx += 1
                hi = parse_add()
                if peek() != ")" or not math.isfinite(lo) or not math.isfinite(hi) or lo > hi:
                    raise ValueError
                idx += 1
                val = narrow(max(lo, min(hi, val)))
            elif name in ("min", "max", "minimum", "maximum", "hypot", "copysign", "atan2", "pow", "rem_euclid"):
                rhs = parse_add()
                if peek() != ")":
                    raise ValueError
                idx += 1
                if name in ("minimum", "maximum"):
                    choose = min if name == "minimum" else max
                    if math.isnan(val) or math.isnan(rhs):
                        val = math.nan
                    elif val == rhs == 0.0:
                        # IEEE minimum and maximum order -0.0 before +0.0.
                        val = math.copysign(0.0, choose(math.copysign(1.0, val), math.copysign(1.0, rhs)))
                    else:
                        val = narrow(choose(val, rhs))
                elif name == "hypot":
                    val = narrow(math.hypot(val, rhs))
                elif name == "atan2":
                    val = narrow(math.atan2(val, rhs))
                elif name == "copysign":
                    val = narrow(math.copysign(val, rhs))
                elif name == "pow":
                    try:
                        val = narrow(math.pow(val, rhs))
                    except ValueError:
                        if allow_nonfinite:
                            val = math.nan
                        else:
                            raise
                    except OverflowError:
                        if allow_nonfinite:
                            val = math.inf
                        else:
                            raise
                elif name == "rem_euclid":
                    if rhs == 0.0:
                        if allow_nonfinite:
                            val = math.nan
                            continue
                        raise ValueError
                    r = math.fmod(val, rhs)
                    if r < 0.0:
                        r += abs(rhs)
                    val = narrow(r)
                else:
                    val = narrow(min(val, rhs) if name == "min" else max(val, rhs))
            else:
                if peek() != ")":
                    raise ValueError
                idx += 1
                if name == "sqrt":
                    if val < 0.0:
                        if allow_nonfinite:
                            val = math.nan
                            continue
                        raise ValueError
                    val = narrow(math.sqrt(val))
                elif name == "fract":
                    if not math.isfinite(val):
                        if allow_nonfinite:
                            val = math.nan
                            continue
                        raise ValueError
                    val = narrow(val - math.trunc(val))
                elif name == "signum":
                    if math.isnan(val):
                        if allow_nonfinite:
                            continue
                        raise ValueError
                    val = math.copysign(1.0, val)
                elif name in _TRIG_METHODS:
                    # Predicates need the IEEE result even for domain errors and overflow.
                    try:
                        val = _TRIG_METHODS[name](val)
                    except ValueError:
                        val = math.nan
                    except OverflowError:
                        val = math.copysign(math.inf, val) if name == "sinh" else math.inf
                    val = narrow(val)
                elif name == "log1p":
                    if val == -1.0 or val < -1.0:
                        if allow_nonfinite:
                            val = -math.inf if val == -1.0 else math.nan
                            continue
                        raise ValueError
                    val = narrow(math.log1p(val))
                elif name in ("ln", "log2", "log10"):
                    if val <= 0.0:
                        if allow_nonfinite:
                            val = -math.inf if val == 0.0 else math.nan
                            continue
                        raise ValueError
                    log_fn = {"ln": math.log, "log2": math.log2, "log10": math.log10}[name]
                    val = narrow(log_fn(val))
                elif name in ("erf", "erfc"):
                    val = narrow(math.erf(val) if name == "erf" else math.erfc(val))
                elif name in ("exp", "exp2", "expm1"):
                    exp_fn = {"exp": math.exp, "exp2": math.exp2, "expm1": math.expm1}[name]
                    try:
                        val = narrow(exp_fn(val))
                    except OverflowError:
                        if allow_nonfinite:
                            val = math.inf
                            continue
                        raise ValueError from None
                elif not math.isfinite(val) and allow_nonfinite:
                    val = abs(val) if name == "abs" else val
                else:
                    fn = {
                        "abs": abs,
                        "floor": math.floor,
                        "ceil": math.ceil,
                        "round": round_half_away,
                        "round_ties_even": lambda x: round(x, 0),
                        "trunc": math.trunc,
                        "cbrt": cbrt_exact,
                    }[name]  # type: ignore[index]
                    val = narrow(float(fn(val)))
        return val

    try:
        result = parse_add()
    except ValueError:
        return None
    return (result, converted or expr_suffix) if idx == len(toks) else None


def _eval_float_expr(text: str) -> float | None:
    """Safely evaluate floating-point arithmetic const expressions (`+`, `-`, `*`, `/`, parens)."""
    res = _eval_float_expr_typed(text)
    return res[0] if res is not None else None


def _join_expr_tokens(tokens: list[str]) -> str:
    return (
        " ".join(tokens)
        .replace("< <", "<<")
        .replace("> >", ">>")
        .replace("= =", "==")
        .replace("! =", "!=")
        .replace("< =", "<=")
        .replace("> =", ">=")
        .replace("& &", "&&")
        .replace("| |", "||")
    )


def _match_brace_block(tokens: list[str], start: int) -> int | None:
    """Return the index of the matching `}` for `tokens[start] == '{'`, or None."""
    if start >= len(tokens) or tokens[start] != "{":
        return None
    depth = 0
    for idx in range(start, len(tokens)):
        if tokens[idx] == "{":
            depth += 1
        elif tokens[idx] == "}":
            depth -= 1
            if depth == 0:
                return idx
    return None


def _parse_if_expr(tokens: list[str]) -> tuple[list[str], list[str], list[str]] | None:
    """Parse a top-level `if <cond> { <then> } else { <else> }` (or `else if ...`) token list."""
    if not tokens or tokens[0] != "if":
        return None
    depth = 0
    then_open: int | None = None
    for idx in range(1, len(tokens)):
        tok = tokens[idx]
        if tok in ("(", "["):
            depth += 1
        elif tok in (")", "]"):
            depth -= 1
            if depth < 0:
                return None
        elif tok == "{" and depth == 0:
            then_open = idx
            break
    if then_open is None or depth != 0:
        return None
    cond_tokens = tokens[1:then_open]
    if not cond_tokens:
        return None
    then_close = _match_brace_block(tokens, then_open)
    if then_close is None:
        return None
    then_tokens = tokens[then_open + 1 : then_close]
    if not then_tokens:
        return None
    else_idx = then_close + 1
    if else_idx >= len(tokens) or tokens[else_idx] != "else":
        return None
    after_else = else_idx + 1
    if after_else >= len(tokens):
        return None
    if tokens[after_else] == "{":
        else_close = _match_brace_block(tokens, after_else)
        if else_close is None or else_close != len(tokens) - 1:
            return None
        else_tokens = tokens[after_else + 1 : else_close]
        if not else_tokens:
            return None
        return cond_tokens, then_tokens, else_tokens
    if tokens[after_else] == "if":
        else_tokens = tokens[after_else:]
        if _parse_if_expr(else_tokens) is None:
            return None
        return cond_tokens, then_tokens, else_tokens
    return None


def _eval_if_expr(tokens: list[str]) -> int | float | str | None:
    """Evaluate a top-level constant `if <cond> { <then> } else { <else> }` expression."""
    chosen = _if_chosen(tokens)
    return None if chosen is None else literal(chosen)


def _decode_byte_string(inside: str) -> bytes | None:
    """Decode a Blood byte-string literal body (`b"..."`) into bytes, or None on unsupported escapes/non-ASCII."""
    out = bytearray()
    pos = 0
    simple = {"n": 10, "r": 13, "t": 9, "\\": 92, '"': 34, "'": 39, "0": 0}
    while pos < len(inside):
        ch = inside[pos]
        if ch == "\\":
            if pos + 1 >= len(inside):
                return None
            esc = inside[pos + 1]
            if esc in simple:
                out.append(simple[esc])
                pos += 2
            elif esc == "x" and pos + 4 <= len(inside):
                try:
                    out.append(int(inside[pos + 2 : pos + 4], 16))
                except ValueError:
                    return None
                pos += 4
            else:
                return None
        else:
            code = ord(ch)
            if code > 127:
                return None
            out.append(code)
            pos += 1
    return bytes(out)


def _eval_to_float(tokens: list[str]) -> float | None:
    """Evaluate `<expr>.to_f32()` / `<expr>.to_f64()` for supported numeric constant receivers."""
    if len(tokens) < 5 or tokens[-4] != "." or tokens[-3] not in ("to_f32", "to_f64"):
        return None
    if tokens[-2] != "(" or tokens[-1] != ")":
        return None
    target_ty = tokens[-3][3:]
    recv_tokens = tokens[:-4]
    if not recv_tokens:
        return None
    recv_expr = _join_expr_tokens(recv_tokens)
    recv_val: int | float | None = _eval_int_expr(recv_expr)
    if recv_val is None:
        recv_val = _eval_float_expr("".join(recv_tokens))
    if recv_val is None:
        return None
    try:
        val = float(recv_val)
        if target_ty == "f32":
            val = struct_.unpack("<f", struct_.pack("<f", val))[0]
    except (struct_.error, ValueError, OverflowError):
        return None
    return val if math.isfinite(val) else None


def _eval_float_to_bits(tokens: list[str]) -> tuple[int, str] | None:
    """Evaluate `<float-expr>.to_bits()` returning `(bits, target_int_type)` for typed `f32`/`f64` receivers."""
    joined = "".join(tokens)
    match = re.fullmatch(r"(.+)\.to_bits\(\s*\)", joined)
    if match is None:
        return None
    recv = _eval_float_expr_typed(match[1], allow_nonfinite=True)
    if recv is None or recv[1] not in ("f32", "f64"):
        return None
    val, suffix = recv
    try:
        if suffix == "f32":
            return struct_.unpack("<I", struct_.pack("<f", val))[0], "u32"
        return struct_.unpack("<Q", struct_.pack("<d", val))[0], "u64"
    except (struct_.error, OverflowError):
        return None


def _split_tokens(tokens: list[str], sep: str) -> list[list[str]] | None:
    """Split tokens on a top-level separator; None when brackets do not balance."""
    parts: list[list[str]] = []
    depth, start = 0, 0
    for i, tok in enumerate(tokens):
        depth += (tok in ("(", "[", "{")) - (tok in (")", "]", "}"))
        if depth < 0:
            return None
        if depth == 0 and tok == sep:
            parts.append(tokens[start:i])
            start = i + 1
    if depth != 0:
        return None
    parts.append(tokens[start:])
    return parts


_ENUM_CTX: tuple[dict[str, int], dict[str, str], dict[str, set[str]]] | None = None


def _match_arms(tokens: list[str]) -> list[tuple[list[str], list[str]]] | None:
    """Split the inside of a `match` brace into (pattern, expression) arms, with or without commas."""
    arrows: list[int] = []
    depth, i = 0, 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("(", "[", "{"):
            depth += 1
        elif tok in (")", "]", "}"):
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0 and tok == "if" and tokens[max(0, i - 2) : i] != ["=", ">"]:
            # A guard can end in a literal. Do not mistake it for the arm's pattern.
            return None
        elif depth == 0 and tok == "=" and i + 1 < len(tokens) and tokens[i + 1] == ">":
            arrows.append(i)
            i += 2
            continue
        i += 1
    if depth != 0 or not arrows:
        return None
    starts: list[int] = []
    for arrow in arrows:
        if arrow == 0:
            return None
        last = arrow - 1
        while last >= 0 and tokens[last] == ",":
            last -= 1
        if last < 0:
            return None
        start = last - 1 if last > 0 and tokens[last - 1] in ("-", "+") else last
        while start > 0 and tokens[start - 1] == "|":
            last = start - 2
            if last < 0 or tokens[last] in ("|", ",", ">"):
                return None
            start = last - 1 if last > 0 and tokens[last - 1] in ("-", "+") else last
        starts.append(start)
    if starts[0] != 0:
        return None
    arms: list[tuple[list[str], list[str]]] = []
    for k, arrow in enumerate(arrows):
        end = starts[k + 1] if k + 1 < len(arrows) else len(tokens)
        if starts[k] >= arrow or end <= arrow + 2:
            return None
        pattern = tokens[starts[k] : arrow]
        expr = tokens[arrow + 2 : end]
        while expr and expr[-1] == ",":
            expr = expr[:-1]
        if not expr:
            return None
        arms.append((pattern, expr))
    return arms


def _split_or_pattern(tokens: list[str]) -> list[list[str]]:
    """Split an arm's pattern into its alternatives (`1i32 | 2i32`)."""
    alternatives: list[list[str]] = [[]]
    for tok in tokens:
        if tok == "|":
            alternatives.append([])
        else:
            alternatives[-1].append(tok)
    return alternatives


def _match_chosen(tokens: list[str]) -> list[str] | None:
    """Return the token list of the chosen arm of a constant `match` (bool, typed integer, or enum)."""
    if not tokens or tokens[0] != "match" or "{" not in tokens:
        return None
    open_idx, depth = None, 0
    for i in range(1, len(tokens)):
        tok = tokens[i]
        if tok in ("(", "["):
            depth += 1
        elif tok in (")", "]"):
            depth -= 1
        elif tok == "{" and depth == 0:
            open_idx = i
            break
    if open_idx is None:
        return None
    cond_tokens = tokens[1:open_idx]
    if not cond_tokens:
        return None
    depth, close = 0, None
    for i in range(open_idx, len(tokens)):
        if tokens[i] in ("(", "[", "{"):
            depth += 1
        elif tokens[i] in (")", "]", "}"):
            depth -= 1
            if depth == 0 and tokens[i] == "}":
                close = i
                break
    if close is None or close != len(tokens) - 1:
        return None
    cond_text = _join_expr_tokens(cond_tokens)
    cond_bool = _eval_bool_expr(cond_text)
    if cond_bool is None:
        value = _value_tokens(cond_tokens)
        if value is not None and value[1]:
            cond_bool = value[0]
    cond_int: tuple[int, str | None] | None = None
    cond_enum: tuple[str, str] | None = None
    cond_string: str | None = None
    if cond_bool is None:
        cond_int = _eval_int_expr_typed(cond_text)
        if cond_int is None or cond_int[1] is None:
            if _ENUM_CTX is not None and len(cond_tokens) == 1 and cond_tokens[0] in _ENUM_CTX[1]:
                variant = cond_tokens[0]
                cond_enum = variant, _ENUM_CTX[1][variant]
            elif len(cond_tokens) == 1 and quoted(cond_tokens[0]) is not None and not cond_tokens[0].startswith("r"):
                decoded = literal(cond_tokens)
                if not isinstance(decoded, str):
                    return None
                cond_string = decoded
            else:
                return None
    arms = _match_arms(tokens[open_idx + 1 : close])
    if arms is None:
        return None
    cases: dict[object, list[str]] = {}
    alternatives = [(pattern, expr) for alts, expr in arms for pattern in _split_or_pattern(alts)]
    for pattern, expr in alternatives:
        if pattern == ["_"]:
            key: object = None
        elif cond_bool is not None:
            if len(pattern) != 1 or pattern[0] not in ("true", "false"):
                return None
            key = pattern[0] == "true"
        elif cond_enum is not None:
            if len(pattern) != 1 or _ENUM_CTX is None or pattern[0] not in _ENUM_CTX[0]:
                return None
            if _ENUM_CTX[1].get(pattern[0]) != cond_enum[1]:
                return None
            key = pattern[0]
        elif cond_string is not None:
            if len(pattern) != 1 or quoted(pattern[0]) is None or pattern[0].startswith("r"):
                return None
            pval = literal(pattern)
            if not isinstance(pval, str):
                return None
            key = pval
        else:
            pval = _eval_int_expr_typed(_join_expr_tokens(pattern))
            if pval is None or pval[1] != cond_int[1]:
                return None
            key = pval[0]
        if key in cases:
            return None
        cases[key] = expr
    if cond_bool is not None:
        if cond_bool not in (True, False):
            return None
        if (True not in cases or False not in cases) and None not in cases:
            return None
        key = bool(cond_bool) if bool(cond_bool) in cases else None
    elif cond_enum is not None:
        variants = _ENUM_CTX[2].get(cond_enum[1], set()) if _ENUM_CTX is not None else set()
        if None not in cases and not variants.issubset(cases):
            return None
        key = cond_enum[0] if cond_enum[0] in cases else None
    elif cond_string is not None:
        if None not in cases:
            return None
        key = cond_string if cond_string in cases else None
    else:
        if None not in cases:
            return None
        key = cond_int[0] if cond_int[0] in cases else None
    return cases.get(key)


def _eval_match_expr(tokens: list[str]) -> int | float | str | None:
    chosen = _match_chosen(tokens)
    return None if chosen is None else literal(chosen)


def _block_final(tokens: list[str]) -> list[str] | None:
    """Evaluate the `let` bindings of a constant block and return the substituted trailing expression tokens."""
    if len(tokens) < 3 or tokens[0] != "{" or tokens[-1] != "}":
        return None
    body = tokens[1:-1]
    parts = _split_tokens(body, ";")
    if parts is None or not parts or not parts[-1]:
        return None
    statements, final = parts[:-1], parts[-1]
    env: dict[str, tuple[str, int | float]] = {}
    for statement in statements:
        if len(statement) < 4 or statement[0] != "let":
            return None  # only simple let bindings are supported
        name = statement[1]
        if not re.fullmatch(r"[A-Za-z_]\w*", name):
            return None
        rest = statement[2:]
        kind: str | None = None
        if rest and rest[0] == ":":
            if len(rest) < 2 or rest[1] not in (*INTS_AND_FLOATS, "bool"):
                return None
            kind = rest[1]
            rest = rest[2:]
        if not rest or rest[0] != "=" or len(rest) == 1:
            return None
        expr = rest[1:]
        substituted, changed = _substitute_consts(expr, env)
        if changed:
            expr = substituted
        value = typed(expr, kind) if kind is not None else literal(expr)
        if value is None or isinstance(value, (str, bytes)):
            return None
        if kind is not None:
            if kind in ("f32", "f64") and not isinstance(value, float):
                return None
            if kind in _INT_TYPES and not isinstance(value, int):
                return None
        as_bool = kind == "bool" or _eval_bool_expr(_join_expr_tokens(expr)) is not None
        if as_bool:
            env[name] = ("bool", int(value))
        elif isinstance(value, float):
            env[name] = ("", value)
        else:
            env[name] = ("", value)
    final_expr, changed = _substitute_consts(final, env)
    return final_expr or None


def _eval_block_expr(tokens: list[str]) -> int | float | str | bool | None:
    final_tokens = _block_final(tokens)
    return None if final_tokens is None else literal(final_tokens)


def _if_chosen(tokens: list[str]) -> list[str] | None:
    parsed = _parse_if_expr(tokens)
    if parsed is None:
        return None
    cond_tokens, then_tokens, else_tokens = parsed
    cond = _eval_bool_expr(_join_expr_tokens(cond_tokens))
    if cond is None:
        value = _value_tokens(cond_tokens)
        if value is None:
            return None
        cond = value[0]
    return then_tokens if cond else else_tokens


def _construct_end(tokens: list[str], start: int) -> int | None:
    """Index past a complete `match`, `if`, or `{ ... }` construct starting at start."""
    tok = tokens[start]
    if tok == "{":
        close = _match_brace_block(tokens, start)
        return close + 1 if close is not None else None
    if tok == "match":
        depth = 0
        for i in range(start + 1, len(tokens)):
            t = tokens[i]
            if t in ("(", "["):
                depth += 1
            elif t in (")", "]"):
                depth -= 1
            elif t == "{" and depth == 0:
                close = _match_brace_block(tokens, i)
                return close + 1 if close is not None else None
        return None
    if tok == "if":
        depth, then_open = 0, None
        for i in range(start + 1, len(tokens)):
            t = tokens[i]
            if t in ("(", "["):
                depth += 1
            elif t in (")", "]"):
                depth -= 1
            elif t == "{" and depth == 0:
                then_open = i
                break
        if then_open is None:
            return None
        close = _match_brace_block(tokens, then_open)
        if close is None:
            return None
        end = close + 1
        if end >= len(tokens) or tokens[end] != "else":
            return None
        if tokens[end + 1] == "{":
            close = _match_brace_block(tokens, end + 1)
            return close + 1 if close is not None else None
        if tokens[end + 1] == "if":
            return _construct_end(tokens, end + 1)
        return None
    return None


def _value_tokens(tokens: list[str]) -> tuple[int | float | str, bool] | None:
    """Evaluate a nested constant expression and say whether it came from a boolean context."""
    tokens = _replace_nested_const_exprs(tokens)
    if tokens and tokens[0] in ("if", "match", "{"):
        end = _construct_end(tokens, 0)
        if end == len(tokens):
            chosen = None
            if tokens[0] == "match":
                chosen = _match_chosen(tokens)
            elif tokens[0] == "{":
                chosen = _block_final(tokens)
            else:
                chosen = _if_chosen(tokens)
            if chosen is None:
                return None
            return _value_tokens(chosen)
    as_bool = _eval_bool_expr(_join_expr_tokens(tokens))
    if as_bool is not None:
        return as_bool, True
    value = literal(tokens)
    if value is None or isinstance(value, bytes):
        return None
    return value, False


def _token_for(tokens: list[str]) -> str | None:
    result = _value_tokens(tokens)
    if result is None:
        return None
    value, is_bool = result
    if isinstance(value, str):
        return None
    if is_bool:
        return "true" if value else "false"
    if isinstance(value, float):
        suffix = (
            "f32"
            if any(t.lower().endswith("f32") for t in tokens)
            else "f64"
            if any(t.lower().endswith("f64") for t in tokens)
            else ""
        )
        return f"{value!r}{suffix}"
    suffix = ""
    for tok in reversed(tokens):
        match = re.search(r"[iu](?:8|16|32|64|size)$", tok)
        if match:
            suffix = match.group(0)
            break
    return f"{value}{suffix}"


def _replace_nested_const_exprs(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        if tokens[i] in ("if", "match", "{"):
            end = _construct_end(tokens, i)
            if end is not None:
                sub = tokens[i:end]
                chosen = None
                if sub[0] == "match":
                    chosen = _match_chosen(sub)
                elif sub[0] == "{":
                    chosen = _block_final(sub)
                else:
                    chosen = _if_chosen(sub)
                rep = _token_for(chosen) if chosen is not None else None
                if rep is not None:
                    out.append(rep)
                else:
                    out.extend(sub)
                i = end
                continue
        out.append(tokens[i])
        i += 1
    return out


def literal(tokens: list[str]) -> int | float | str | bytes | None:
    if tokens and tokens[0] in ("if", "match", "{"):
        end = _construct_end(tokens, 0)
        if end == len(tokens):
            if tokens[0] == "if":
                return _eval_if_expr(tokens)
            if tokens[0] == "match":
                return _eval_match_expr(tokens)
            return _eval_block_expr(tokens)
    tokens = _replace_nested_const_exprs(tokens)
    if (to_float := _eval_to_float(tokens)) is not None:
        return to_float
    if (to_bits := _eval_float_to_bits(tokens)) is not None:
        return to_bits[0]
    if (
        len(tokens) == 2
        and tokens[0] == "b"
        and not tokens[1].startswith("r")
        and (inside := quoted(tokens[1])) is not None
    ):
        return _decode_byte_string(inside)
    text = "".join(tokens)
    if text in ("true", "false"):
        return int(text == "true")
    expr_text = _join_expr_tokens(tokens)
    if (bool_val := _eval_bool_expr(expr_text)) is not None:
        return bool_val
    if (value := _parse_number(tokens)) is not None:
        return value
    if (expr_val := _eval_int_expr(expr_text)) is not None:
        return expr_val
    if (float_val := _eval_float_expr(text)) is not None:
        return float_val
    if bits := re.fullmatch(
        r"(?:std\.)?f(32|64)\.from_bits\((?:"
        r"(0[xX][0-9a-fA-F](?:[0-9a-fA-F_]*[0-9a-fA-F])?)|([0-9](?:[0-9_]*[0-9])?)"
        r")(?:u\1)?\)",
        text,
    ):
        size = int(bits[1]) // 8
        digits = (bits[2] or bits[3]).replace("_", "")
        try:
            value = int(digits, 16 if bits[2] else 10)
            data = value.to_bytes(size, "little")
        except (ValueError, OverflowError):
            return None
        return struct_.unpack({4: "<f", 8: "<d"}[size], data)[0]
    if len(tokens) != 1 or (inside := quoted(text)) is None or text.startswith("r"):
        return inside if len(tokens) == 1 else None
    escapes = list(ESCAPE.finditer(inside))
    if any(m[3] and m[3] not in PLAIN or m[4] and m[4] != "$" for m in escapes):  # `${...}` is an expression
        return None
    return ESCAPE.sub(lambda m: chr(int(m[1] or m[2], 16)) if m[1] or m[2] else PLAIN[m[3]] if m[3] else "$", inside)


INTS_AND_FLOATS = ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "isize", "usize", "f32", "f64")
FORMATS = dict(zip(INTS_AND_FLOATS, "bBhHiIqQnNfd", strict=True))


def typed(tokens: list[str], kind: str) -> int | float | str | bytes | None:
    """The literal as its type holds it: an f32 is rounded, and None is a number out of range or of another type."""
    tokens = _replace_inline_struct_fields(tokens)
    if kind in _INT_TYPES and tokens and tokens[0] != "if":
        if (to_bits := _eval_float_to_bits(tokens)) is not None and to_bits[1] != kind:
            return None
        if (
            (typed_int := _eval_int_expr_typed(_join_expr_tokens(tokens))) is not None
            and typed_int[1] is not None
            and typed_int[1] != kind
        ):
            return None
        if (typed_float := _eval_float_expr_typed("".join(tokens))) is not None and (
            (typed_float[1] in _INT_TYPES or typed_float[1] in ("f32", "f64")) and typed_float[1] != kind
        ):
            return None
    if (
        kind in ("f32", "f64")
        and tokens
        and tokens[0] != "if"
        and (typed_float := _eval_float_expr_typed("".join(tokens))) is not None
        and typed_float[1] is not None
        and typed_float[1] != kind
    ):
        return None
    try:
        value = literal(tokens)
        if kind in FORMATS:
            return struct_.unpack(FORMATS[kind], struct_.pack(FORMATS[kind], value))[0]
    except (struct_.error, ValueError, OverflowError):
        return None
    if isinstance(value, bytes):
        return value if kind in ("", "[]") else None
    return value if kind in ("", "bool") or isinstance(value, str) else None


@dataclass
class _ConstTuple:
    first_use: int  # index of the first constant after this declaration
    fields: dict[str, tuple[str, int | float]]


def _tuple_fields(t: Tokens, text: str) -> dict[str, tuple[str, int | float]]:
    """Read a typed tuple literal, retaining each field's own numeric suffix."""
    start = t.at
    try:
        t.take()  # name
        t.take(":")
        t.take("(")
        types = t.arguments()
        t.take("=")
        items = _collect_const_tokens(t, text)
    finally:
        t.at = start
    if len(types) < 2 or not items or items[0] != "(" or items[-1] != ")":
        return {}
    parts = _split_tokens(items[1:-1], ",")
    if parts is None:
        return {}
    if not parts[-1]:
        parts.pop()
    if len(parts) != len(types):
        return {}
    fields = {}
    for i, ((mode, ty), part) in enumerate(zip(types, parts, strict=True)):
        if mode or not part or (ty.name not in FORMATS and ty.name != "bool"):
            return {}
        literal = "".join(part)
        if ty.name == "bool":
            if part not in (["true"], ["false"]):
                return {}
        elif not NUMBER.fullmatch(literal) or Tokens(literal).items != part:
            return {}
        if (element := _eval_element(literal)) is not None and element[0] != ty.name:
            return {}
        value = typed(part, ty.name)
        if not isinstance(value, (int, float)):
            return {}
        fields[str(i)] = ty.name, value
    return fields


def _replace_tuple_fields(items: list[str], tuples: dict[str, _ConstTuple], idx: int, kind: str) -> list[str]:
    # A field on its own must have the destination type, even inside parentheses.
    direct = sum(token not in ("(", ")") for token in items) == 3
    out = []
    i = 0
    while i < len(items):
        if i + 2 < len(items) and items[i + 1] == "." and (i == 0 or items[i - 1] != "."):
            entry = tuples.get(items[i])
            if entry and entry.first_use <= idx and (field := entry.fields.get(items[i + 2])) is not None:
                if direct and kind and kind != field[0]:
                    return items
                tokens = Tokens(_format_element(*field)).items
                if i + 3 < len(items) and items[i + 3] == ".":
                    tokens = ["(", *tokens, ")"]
                out.extend(tokens)
                i += 3
                continue
        out.append(items[i])
        i += 1
    return out


def _substitute_consts(items: list[str], env: dict[str, tuple[str, int | float]]) -> tuple[list[str], bool]:
    """Replace bare identifier tokens matching already-resolved numeric/bool constants."""
    changed = False
    out: list[str] = []
    for i, tok in enumerate(items):
        # The tokenizer keeps a dotted name like MASK.reverse_bits in one token.
        name, dot, method = tok.partition(".")
        entry = env.get(name)
        if entry is not None and dot and (entry[0] not in _INT_TYPES or i + 1 == len(items) or items[i + 1] != "("):
            entry = None
        if entry is not None:
            ckind, cval = entry
            if ckind == "bool":
                out.append("true" if cval else "false")
            elif (ckind in _INT_TYPES and isinstance(cval, int)) or (
                ckind in ("", "f32", "f64") and isinstance(cval, float) and math.isfinite(cval)
            ):
                # Group the receiver so -X .abs() negates the result. Keep a leading minus
                # as its own token for _parse_number when another constant aliases X.
                val_s = f"{cval}{ckind}"
                if val_s.startswith("-"):
                    out.extend(["(", "-", val_s[1:], ")"])
                else:
                    out.extend(["(", val_s, ")"])
            elif isinstance(cval, int) and cval < 0:
                out.extend(["(", str(cval), ")"])
            else:
                out.append(str(cval))
            if dot:
                out.extend([".", method])
            changed = True
        else:
            out.append(tok)
    return out, changed


def constants(texts: list[str]) -> list[Constant]:
    """The `const NAME: TYPE = VALUE` that are not inside a function."""
    found: list[Constant] = []
    tuples: dict[str, _ConstTuple] = {}
    declarations: collections.Counter[str] = collections.Counter()
    pending: list[tuple[int, list[str]]] = []
    arrays: dict[str, _ConstArray] = {}
    for i, text in enumerate(texts):
        t, off, depth = Tokens(text, file=i), False, 0
        while t.peek():
            token = t.take()
            depth += (token in ("(", "[", "{")) - (token in (")", "]", "}"))
            if token == "@target" and not depth and t.accept("("):
                off |= off_system(t.block())
            elif depth or token in (")", "]", "}", "pub", "priv"):
                continue
            elif token == "const":
                if not off:
                    declarations[t.peek().removeprefix("r#")] += 1
                try:
                    constant(t, text, found, off, pending, arrays)
                except Unreadable:
                    # Tuple types are not C declarations, but their fields can be used by one.
                    if not off and t.items[t.at + 1 : t.at + 3] == [":", "("]:
                        with contextlib.suppress(Unreadable):
                            tuples[t.peek().removeprefix("r#")] = _ConstTuple(len(found), _tuple_fields(t, text))
                off = False
            elif not token.startswith("@"):
                off = False
    # Resolve references to earlier scalar constants in a single declaration-order pass
    # so forward and cyclic references stay unchecked.
    env: dict[str, tuple[str, int | float]] = {}
    tuples = {name: entry for name, entry in tuples.items() if declarations[name] == 1}
    pending_by_idx = dict(pending)
    global _ENUM_CTX, _ARRAY_CTX, _STRUCT_CTX, _STR_CTX
    try:
        # A bare name cannot identify which file's array to read.
        _ARRAY_CTX = {name: array for name, array in arrays.items() if declarations[name] == 1}
        _STR_CTX = {}
        parsed = read(texts)
        structs = parsed[1]
        _STRUCT_CTX = {
            name: {field: ty.name for field, ty in struct.fields if not struct.problem}
            for name, struct in structs.items()
            if not struct.problem
        }
        enums = parsed[2]
        variant_values: dict[str, int] = {}
        variant_enum: dict[str, str] = {}
        enum_variants: dict[str, set[str]] = {}
        for enum in enums.values():
            if enum.problem:
                continue
            variants = set()
            for vname, value in enum.variants:
                token = f"{enum.name}.{vname}"
                variant_values[token] = value
                variant_enum[token] = enum.name
                variants.add(token)
            enum_variants[enum.name] = variants
        _ENUM_CTX = (variant_values, variant_enum, enum_variants)
        for idx, c in enumerate(found):
            if c.value is None and idx in pending_by_idx:
                items = pending_by_idx[idx]
                if tuples and "." in items:
                    items = _replace_tuple_fields(items, tuples, idx, c.type)
                sub_items, changed = _substitute_consts(items, env)
                resolved_items = sub_items if changed else items
                if _STRUCT_CTX is not None and c.type in _STRUCT_CTX:
                    struct_value = _parse_struct_literal(resolved_items, _STRUCT_CTX)
                    if struct_value is not None:
                        _STRUCT_VALUES[c.name] = struct_value
                        continue
                val = typed(resolved_items, c.type)
                if val is not None:
                    c.value = val
            if isinstance(c.value, (int, float)):
                env[c.name] = (c.type, c.value)
            elif c.type == "str" and isinstance(c.value, str) and declarations[c.name] == 1:
                _STR_CTX[c.name] = c.value
    finally:
        _ENUM_CTX = None
        _STRUCT_CTX = None
        _STRUCT_VALUES.clear()
        _ARRAY_CTX = None
        _STR_CTX = None
    return found


_CONT_TOKENS = frozenset({"+", "-", "*", "/", "%", "|", "&", "^", "<", ">", "=", "!", "~", ".", "as", ","})
_DECL_STARTERS = frozenset({"const", "pub", "priv", "fn", "struct", "enum", "extern", "use", "mod", "type", "impl"})


def _collect_const_tokens(t: Tokens, text: str) -> list[str]:
    """Collect tokens of a const initializer, continuing across lines for open delimiters or operators."""
    idx = t.at
    n = len(t.items)
    depth = 0
    items: list[str] = []
    while idx < n:
        end = text.find("\n", t.offsets[idx])
        stop = bisect.bisect_left(t.offsets, end) if end >= 0 else n
        if stop == idx:
            stop = idx + 1
        line_tokens = t.items[idx:stop]
        broke = False
        for tok in line_tokens:
            if tok == ";" and depth == 0:
                broke = True
                break
            depth += (tok in ("(", "[", "{")) - (tok in (")", "]", "}"))
            items.append(tok)
        if broke:
            break
        idx = stop
        if idx >= n:
            break
        nxt = t.items[idx]
        if depth > 0 or (items and items[-1] in _CONT_TOKENS):
            continue
        if nxt in _DECL_STARTERS or nxt.startswith("@"):
            break
        if re.match(r"[^\w@]", nxt) or nxt == "as":
            continue
        break
    return items


def constant(
    t: Tokens,
    text: str,
    found: list[Constant],
    off: bool,
    pending: list[tuple[int, list[str]]] | None = None,
    arrays: dict[str, _ConstArray] | None = None,
):
    start = t.at
    try:
        at, name = t.place(), t.take().removeprefix("r#")
        decl = t.type() if t.accept(":") else Type("")
        kind = decl.name
        if t.accept("=") and t.peek() and not off:
            items = _collect_const_tokens(t, text)
            if arrays is not None and kind == "[]" and (array := _parse_const_array(decl, items)) is not None:
                arrays[name] = array
            value = typed(items, kind)
            found.append(Constant(name, kind, value, at))
            if value is None and pending is not None:
                pending.append((len(found) - 1, items))
    finally:
        t.at = start  # so that the brackets are counted
