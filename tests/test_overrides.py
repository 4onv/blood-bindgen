"""--pointer and --array correct what the pointer rules guess."""

from system import native
from test_cli import cli, generated, needs_blood

HEADER = """
typedef struct { int x; } item;
void start(item *handle);
int sum(item *items);
int put(const char *text, int size);
void free_all(int *ids);
"""


def test_pointer_and_array(tmp_path):
    text, _ = generated(
        HEADER, tmp_path, "--pointer", "st*.handle", "--array", "sum.items", "--array", "put.text", "--array", "*.ids"
    )
    assert "fn start(handle: Option<std.ffi.MutPtr<item>>)" in text
    assert "fn sum(@ptr mut items: [item])" in text
    assert "fn put(@ptr text: Option<[u8]>, size: i32)" in text
    assert "fn free_all(@ptr mut ids: [i32])" in text


@needs_blood
def test_verify_repeats_them(tmp_path):
    generated(HEADER, tmp_path, "--pointer", "start.*")
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out


def test_pointer_wins_and_a_glob_skips_values(tmp_path):
    text, _ = generated(HEADER, tmp_path, "--array", "sum.*", "--array", "put.*", "--pointer", "put.text")
    assert native("fn put(text: Option<std.ffi.Ptr<i8>>, size: i32)") in text


def test_a_pattern_that_matches_nothing_is_an_error(tmp_path):
    (tmp_path / "o.h").write_text(HEADER)
    code, out, _ = cli("generate", "o.h", "--name", "o", "--pointer", "stop.*", "-o", "out", cwd=tmp_path)
    assert (code, out["details"]) == (2, ["stop.*"])
    code, out, _ = cli("generate", "o.h", "--name", "o", "--array", "put.size", "-o", "out", cwd=tmp_path)
    assert (code, out["details"]) == (2, ["put.size", "the pointers of put are text"]), out
    (tmp_path / "o.h").write_text("struct opaque;\nvoid f(struct opaque *a);\n")
    code, out, _ = cli("generate", "o.h", "--name", "o", "--array", "f.a", "-o", "out", cwd=tmp_path)
    assert (code, out["error"], out["details"]) == (2, "--pointer or --array cannot apply here", ["f.a"]), out
