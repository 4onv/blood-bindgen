"""The documentation of a C header: which comment describes which declaration.

A missing comment is better than a wrong one, so a comment that may head a whole section is left out.
"""

import bisect
import re
import textwrap

from clang.cindex import CursorKind as K

# Strings are matched so that a `//` inside one is not a comment.
TOKEN = re.compile(rb"""//(?:\\\r?\n|[^\n])*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""", re.S)
DOXYGEN = re.compile(r"/\*\*(?!\*)|/\*!|///(?!/)|//!")
TRAILING_ONLY = re.compile(r"(/\*[*!]|//[/!])<")
# A comment with one of these is about a file or a group.
GROUP = re.compile(r"[@\\]([{}]|(file|name|defgroup|addtogroup|weakgroup)\b)")
RULE = re.compile(r"[-=*#~_+/\\ ]{3,}")
BANNER = re.compile(r"[-=*#~_+/]{5}")
TITLED = {
    "return": "Returns:",
    "returns": "Returns:",
    "note": "Note:",
    "warning": "Warning:",
    "deprecated": "Deprecated:",
    "since": "Since:",
    "see": "See also:",
    "sa": "See also:",
}


class Source:
    """One C file, split into lines of code and comments. Offsets are in bytes, as in libclang."""

    def __init__(self, path: str):
        with open(path, "rb") as f:
            data = f.read()
        self.starts = [0] + [m.end() for m in re.finditer(rb"\n", data)]
        code = bytearray(data)
        self.first: dict[int, tuple] = {}  # line -> (start, end, text) of the first comment that starts there
        self.last: dict[int, tuple] = {}  # line -> the comment that ends there
        for m in TOKEN.finditer(data):
            if m[0][:1] != b"/":
                continue
            c = (m.start(), m.end(), m[0].decode("utf-8", "replace"))
            self.first.setdefault(self.line(c[0]), c)
            self.last[self.line(c[1] - 1)] = c
            code[c[0] : c[1]] = re.sub(rb"[^\n]", b" ", m[0])
        self.data, self.code, self.raw = data, bytes(code), data.split(b"\n")
        self.lines = [line.strip() for line in self.code.split(b"\n")]
        self.preprocessor, continued = set(), False
        for i, line in enumerate(self.lines):
            if continued or line.startswith(b"#"):
                self.preprocessor.add(i)
            continued = i in self.preprocessor and line.endswith(b"\\")

    def line(self, offset: int) -> int:
        return bisect.bisect_right(self.starts, offset) - 1

    def column(self, offset: int) -> int:
        return offset - self.starts[self.line(offset)]

    def blank(self, i: int) -> bool:
        return i >= len(self.raw) or not self.raw[i].strip()

    def alone(self, c) -> bool:
        """Nothing but the comment on its lines."""
        end = self.code.find(b"\n", c[1])
        return not (
            self.code[self.starts[self.line(c[0])] : c[0]].strip()
            or self.code[c[1] : end if end >= 0 else len(self.code)].strip()
        )

    def above(self, line: int) -> list[str]:
        """The comment that touches the line from above: one block, or a run of `//` lines."""
        found, i = [], line - 1
        while (c := self.last.get(i)) and self.alone(c) and not TRAILING_ONLY.match(c[2]):
            if c[2].startswith("/*"):
                return found or [c[2]]
            # A `//` line under the `//` of some code, in the same column, continues that one.
            top = i - 1
            while (p := self.last.get(top)) and p[2].startswith("//") and self.column(p[0]) == self.column(c[0]):
                if not self.alone(p):
                    return found
                top -= 1
            found.insert(0, c[2])
            i -= 1
        return found

    def after(self, end: int, closers: bytes) -> tuple[list[str], int]:
        """The comment after the code on the line where the declaration ends, and that line."""
        line = self.line(end)
        stop = self.code.find(b"\n", end)
        rest = self.code[end : stop if stop >= 0 else len(self.code)]
        found = re.search(b"[" + closers + b"]", rest) if closers else None
        if found:
            end += found.end()
        elif closers and not rest.strip():
            end = self.starts[line] + len(self.code[self.starts[line] : end])
        elif closers:  # the terminator is further down
            end = self.code.find(closers[:1], end) + 1 or end
            line = self.line(end - 1)
        c = next((c for c in (self.first.get(line), self.last.get(line)) if c and c[0] >= end), None)
        if not c or self.data[end : c[0]].strip():
            return [], line
        texts, i = [c[2]], self.line(c[1] - 1) + 1
        while (n := self.first.get(i)) and self.alone(n) and n[2].startswith("//") and c[2].startswith("//"):
            if self.column(n[0]) != self.column(c[0]):
                break
            texts.append(n[2])
            i += 1
        return texts, line

    def run(self, line: int) -> bool:
        """Another declaration follows with no blank line, so a comment above may be about both."""
        i = line + 1
        while (c := self.first.get(i)) and self.alone(c):
            i = self.line(c[1] - 1) + 1
        if self.blank(i) or not self.lines[i] or self.lines[i].startswith(b"}"):
            return False
        return i not in self.preprocessor or re.match(rb"#\s*define\b", self.lines[i]) is not None

    def beginning(self, offset: int) -> int:
        """The first line of the declaration: `typedef`, an attribute or a return type may be higher."""
        i = self.line(offset)
        if i in self.preprocessor:
            return i
        while i and self.lines[i - 1] and i - 1 not in self.preprocessor:
            if self.lines[i - 1].endswith((b";", b"{", b"}", b",")):
                break
            i -= 1
        return i

    def below(self, line: int) -> list[str]:
        """zlib's style: a block right under a function, followed by a blank line."""
        c = self.first.get(line + 1)
        if not c or not c[2].startswith("/*") or not self.alone(c):
            return []
        after = self.line(c[1] - 1) + 1
        return [c[2]] if self.blank(after) else []


def text(comments: list[str]) -> list[str]:
    """The lines of a comment, without its markers."""
    lines = []
    for c in comments:
        if c.startswith("//"):
            lines.append(re.sub(r"^//[/!]?<?", "", c.replace("\\\n", " ")))
            continue
        body = re.sub(r"^/\*+!?<?|\*+/$", "", c).splitlines() or [""]
        rest = [x for x in body[1:] if x.strip()]
        if rest and all(x.lstrip().startswith("*") for x in rest):
            body[1:] = [re.sub(r"^\s*\*+", "", x) for x in body[1:]]
        lines += [body[0].strip(), *textwrap.dedent("\n".join(body[1:])).splitlines()]
    return lines


def clean(lines: list[str]) -> str:
    # One space after the marker is not indentation.
    if all(x.startswith(" ") for x in lines if x.strip()):
        lines = [x[1:] for x in lines]
    out: list[str] = []
    for line in lines:
        # A control character or a Unicode line break must not end the `///` line.
        line = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]", " ", line).rstrip()
        if RULE.fullmatch(line.strip()):
            line = ""
        line = re.sub(r"^(\s*)[@\\](?:brief|short)\s+", r"\1", line)
        line = re.sub(r"^(\s*)[@\\]t?param(?:\[[\w, ]+\])?\s+(\w+)\s+(?=\S)", r"\1`\2`: ", line)
        line = re.sub(rf"^(\s*)[@\\]({'|'.join(TITLED)})\b", lambda m: m[1] + TITLED[m[2]], line)
        line = re.sub(r"(?<!\w)[@\\][acp] (\w+)", r"`\1`", line)
        if line or (out and out[-1]):
            out.append(line)
    doc = "\n".join(out).rstrip()
    return "" if doc.isdigit() else doc  # `/* 3 */` only repeats the value


def describe(source: Source, cursor, kind: str) -> str:
    start, end = cursor.extent.start.offset, cursor.extent.end.offset
    first = source.beginning(start)
    closers = {"function": b";", "typedef": b";", "field": b";", "constant": b",}"}.get(kind, b"")
    if cursor.kind == K.MACRO_DEFINITION:
        closers = b""
    trailing, line = source.after(end, closers) if kind != "struct" else ([], source.line(end))
    above = source.above(first)
    if above:
        lines = text(above)
        words = [x for x in lines if x.strip() and not RULE.fullmatch(x.strip())]
        framed = len(words) <= 2 and BANNER.search("\n".join(above)) is not None
        section = False
        if not DOXYGEN.match(above[0]) and kind != "struct" and source.run(line):
            named = re.search(rf"\b{re.escape(cursor.spelling)}\b", "\n".join(words))
            section = not named and (kind == "constant" or len(words) == 1 or bool(trailing))
        if framed or section or GROUP.search("\n".join(above)):
            above = []
    if kind == "function" and not above and not trailing:
        above = source.below(line)
        if GROUP.search("\n".join(above)):
            above = []
    parts = [clean(text(x)) for x in (above, trailing) if not GROUP.search("\n".join(x))]
    return "\n".join(p for p in parts if p)


def collect(tu, typedefs: dict[str, str]) -> dict[tuple, str]:
    """{(kind, name) or ("field", struct, field): text}"""
    sources: dict[str, Source] = {}
    docs: dict[tuple, str] = {}

    def add(key: tuple, cursor, kind: str):
        file = cursor.extent.start.file
        if not file or key in docs:
            return
        if file.name not in sources:
            sources[file.name] = Source(file.name)
        if found := describe(sources[file.name], cursor, kind):
            docs[key] = found

    def walk(c, owner: str):
        if c.kind == K.FUNCTION_DECL:
            add(("function", c.spelling), c, "function")
        elif c.kind == K.MACRO_DEFINITION:
            add(("constant", c.spelling), c, "constant")
        elif c.kind == K.ENUM_DECL:
            for e in c.get_children():
                add(("constant", e.spelling), e, "constant")
        elif c.kind in (K.STRUCT_DECL, K.UNION_DECL):
            name = typedefs.get(c.get_usr()) or c.spelling
            if c.is_definition():
                add(("struct", name), c, "struct")
                for child in c.get_children():
                    walk(child, name)
        elif c.kind == K.FIELD_DECL:
            add(("field", owner, c.spelling), c, "field")

    children = list(tu.cursor.get_children())
    for c in children:
        walk(c, "")
    # A typedef documents a struct that has no comment of its own, such as an opaque one.
    for c in children:
        if c.kind == K.TYPEDEF_DECL:
            d = c.underlying_typedef_type.get_canonical().get_declaration()
            if d.kind == K.STRUCT_DECL:
                add(("struct", typedefs.get(d.get_usr()) or d.spelling), c, "typedef")
    return docs
