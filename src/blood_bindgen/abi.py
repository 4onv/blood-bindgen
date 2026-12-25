"""Compare how Blood and clang pass every argument and result, as spelled in their LLVM IR."""

import re

ATTRIBUTES = re.compile(
    r"\b(noundef|nonnull|noalias|nocapture|readonly|writeonly|writable|dead_on_unwind|dso_local|"
    r"captures\([^)]*\)|dereferenceable\(\d+\)|extern_weak|hidden|protected)\s*"
)
INTEGER_REGISTERS = 6  # x86-64 System V


def split(text: str) -> list[str]:
    """Split at top-level commas."""
    parts, depth, current = [], 0, ""
    for c in text:
        depth += (c in "<([{") - (c in ">)]}")
        if c == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += c
    return parts + ([current.strip()] if current.strip() else [])


def normal(text: str) -> str:
    text = ATTRIBUTES.sub("", text)
    text = re.sub(r"\b(byval|sret)\((?:[^()]|\([^()]*\))*\)", r"\1", text)
    text = re.sub(r"%[\w.]+", "", text)
    text = re.sub(r"\bi1 zeroext\b|\bzeroext i1\b|\bzeroext i8\b", "i8 zeroext", text)  # bool
    text = re.sub(r"\bptr\b(?! (?:byval|sret))", "i64", text)  # pointers travel as integers
    return " ".join(text.split())


def declarations(ir: str) -> dict[str, tuple[str, list[str]]]:
    """{function: (result, arguments)}"""
    found = {}
    for m in re.finditer(r'^declare (.*?)@"?([\w.$]+)"?\((.*)\)[^()]*$', ir, re.M):
        found[m[2]] = normal(m[1]), [normal(a) for a in split(m[3])]
    return found


def pieces(argument: str) -> list[str]:
    """A struct passed as {a, b} uses the same registers as the arguments a, b."""
    return split(argument[1:-1]) if argument.startswith("{") else [argument]


def register(piece: str) -> tuple[str, int] | None:
    """(register class, bytes) of a part of a struct."""
    if re.fullmatch(r"i\d+", piece):
        return "integer", int(piece[1:]) // 8
    return {"float": ("sse", 4), "double": ("sse", 8), "<2 x float>": ("sse", 8)}.get(piece)


def fits(a: str, b: str, need: int) -> bool:
    """Blood and clang may give a part of a struct different widths, if both hold its `need` bytes of data."""
    x, y = register(a), register(b)
    return a == b or bool(need and x and y and x[0] == y[0] and min(x[1], y[1]) >= need)


def same(ours, theirs, needs=((0, 0), [])) -> bool:
    """`needs` is for the result and for each argument of the C function: the bytes of data in each eightbyte
    of a struct passed by value, and zeros for anything else, which must be spelled the same."""
    if ours is None or theirs is None:
        return False
    result, needed = needs
    a, b = pieces(ours[0]), pieces(theirs[0])
    if len(a) != len(b) or not all(map(fits, a, b, result)):
        return False
    wanted, params = [], iter(needed)
    for argument in ours[1]:
        need = (0, 0) if argument.startswith("ptr sret") else next(params, (0, 0))
        wanted += zip(pieces(argument), need, strict=False)
    other = [p for argument in theirs[1] for p in pieces(argument)]
    if len(wanted) != len(other):
        return False
    used = 0
    for (a, need), b in zip(wanted, other, strict=True):
        # Once the registers run out, clang spells a small struct on the stack as an integer and Blood as byval.
        stacked = used >= INTEGER_REGISTERS and a.startswith("ptr byval") and re.fullmatch(r"i\d+", b)
        if not fits(a, b, need) and not stacked:
            return False
        used += bool(re.match(r"i\d+|ptr sret", b))
    return True


def differences(names: list[str], ours: str, theirs: str, needs: dict) -> list[str]:
    a, b = declarations(ours), declarations(theirs)
    return [
        f"{n}: Blood passes {a.get(n)}, C expects {b.get(n)}" for n in names if not same(a.get(n), b.get(n), needs[n])
    ]
