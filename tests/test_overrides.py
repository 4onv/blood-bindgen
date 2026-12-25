"""--pointer and --array correct what the pointer rules guess."""

from system import native
from test_cli import cli, needs_blood

HEADER = """
typedef struct { int x; } item;
void start(item *handle);
int sum(item *items);
int put(const char *text, int size);
"""


def test_pointer_and_array(tmp_path):
    (tmp_path / "o.h").write_text(HEADER)
    flags = ["--pointer", "st*.handle", "--array", "sum.items", "--array", "put.text"]
    code, out, _ = cli("generate", "o.h", "--name", "o", *flags, "-o", "out", cwd=tmp_path)
    assert code == 0, out
    text = (tmp_path / "out/src/bindings.blood").read_text()
    assert "fn start(handle: Option<std.ffi.MutPtr<item>>)" in text
    assert "fn sum(@ptr mut items: [item])" in text
    assert "fn put(@ptr text: Option<[u8]>, size: i32)" in text


@needs_blood
def test_verify_repeats_them(tmp_path):
    (tmp_path / "o.h").write_text(HEADER)
    cli("generate", "o.h", "--name", "o", "--pointer", "start.*", "-o", "out", cwd=tmp_path)
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out


def test_pointer_wins_and_a_glob_skips_values(tmp_path):
    (tmp_path / "o.h").write_text(HEADER)
    flags = ["--array", "sum.*", "--array", "put.*", "--pointer", "put.text"]
    code, out, _ = cli("generate", "o.h", "--name", "o", *flags, "-o", "out", cwd=tmp_path)
    assert code == 0, out
    assert (
        native("fn put(text: Option<std.ffi.Ptr<i8>>, size: i32)") in (tmp_path / "out/src/bindings.blood").read_text()
    )


def test_a_pattern_that_matches_nothing_is_an_error(tmp_path):
    (tmp_path / "o.h").write_text(HEADER)
    code, out, _ = cli("generate", "o.h", "--name", "o", "--pointer", "stop.*", "-o", "out", cwd=tmp_path)
    assert (code, out["details"]) == (2, ["stop.*"])
    code, out, _ = cli("generate", "o.h", "--name", "o", "--array", "put.size", "-o", "out", cwd=tmp_path)
    assert code == 2, out
