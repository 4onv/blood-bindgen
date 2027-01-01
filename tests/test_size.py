"""`.github/size.json` is the ceiling of `src`: room for features, but not for copies and accidents."""

import io
import json
import pathlib
import tokenize

SRC = pathlib.Path(__file__).parent.parent / "src"
PUNCT = {"(", ")", "[", "]", "{", "}", ","}
SKIP = {
    tokenize.COMMENT,
    tokenize.NL,
    tokenize.NEWLINE,
    tokenize.INDENT,
    tokenize.DEDENT,
    tokenize.ENDMARKER,
    tokenize.ENCODING,
}


def tokens(path: pathlib.Path) -> int:
    found = tokenize.generate_tokens(io.StringIO(path.read_text()).readline)
    return sum(1 for t in found if t.type not in SKIP and not (t.type == tokenize.OP and t.string in PUNCT))


def test_src_does_not_grow():
    cap = json.loads(pathlib.Path(__file__).parent.parent.joinpath(".github/size.json").read_text())
    files = sorted(
        f
        for f in SRC.rglob("*")
        if f.is_file() and not any(part == "__pycache__" or part.endswith(".egg-info") for part in f.parts)
    )
    lines = sum(len(p.read_text(errors="replace").splitlines()) for p in files)
    count = sum(tokens(p) for p in files if p.suffix == ".py")
    assert lines <= cap["lines"], f"src has {lines} lines, ceiling {cap['lines']}: look for code that repeats"
    assert count <= cap["tokens"], f"src has {count} tokens, ceiling {cap['tokens']}"
