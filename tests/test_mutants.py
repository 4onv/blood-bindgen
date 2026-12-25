"""Mistakes that `verify` once accepted, found by altering bindings and the model behind them."""

import shutil

import pytest
from test_cli import needs_blood

from blood_bindgen import cli
from blood_bindgen.model import Failure, Scalar

HEADER = """
typedef struct pair { int left; char *name; } pair;
union number { int i; float f; };
struct __attribute__((packed)) wire { char tag; int list[3]; };
typedef struct { int x; int X; } caps;  // two fields
#define LIMIT 3
int first(int a, int b);
int second(int a, int b);
void fill(int *items, int count);
int read_all(pair *p, union number *n, struct wire *w, caps *c);
int sum_all(union number *items, int count);
"""


def command(*args):
    a = cli.arguments([str(x) for x in args])
    return getattr(cli, a.command)(a)


@pytest.fixture(scope="module")
def package(tmp_path_factory):
    folder = tmp_path_factory.mktemp("mutants")
    (folder / "m.h").write_text(HEADER)
    command("generate", folder / "m.h", "--name", "m", "--lib", "m", "-o", folder / "out")
    assert command("verify", folder / "out")["ok"]
    return folder / "out"


BINDINGS, MANIFEST = "src/bindings.blood", "package.blood"
SECOND = "    fn second(a: i32, b: i32) -> i32 = "


@needs_blood
@pytest.mark.parametrize(
    "file, good, bad",
    [
        (BINDINGS, '"first"\n' + SECOND + '"second"', '"second"\n' + SECOND + '"first"'),
        (BINDINGS, "    fn first(", '    fn ghost(a: i64) = "second"\n    fn first('),
        (BINDINGS, "Address { bits: p.raw() }", "Address { bits: 0 }"),
        (MANIFEST, 'libs: ["m"]', "libs: []"),
    ],
    ids=["symbol", "added", "helper", "lib"],
)
def test_verify_rejects_an_edit_that_c_cannot_see(package, tmp_path, file, good, bad):
    shutil.copytree(package, tmp_path, dirs_exist_ok=True)
    text = (tmp_path / file).read_text()
    assert good in text
    (tmp_path / file).write_text(text.replace(good, bad, 1))
    with pytest.raises(Failure) as e:
        command("verify", tmp_path)
    assert (e.value.code, e.value.error) == (1, "the package is not what generate writes")


@needs_blood
def test_comments_may_change(package, tmp_path):
    shutil.copytree(package, tmp_path, dirs_exist_ok=True)
    path = tmp_path / BINDINGS
    path.write_text(path.read_text().replace("pub const LIMIT", "/// Added by hand.\npub const LIMIT"))
    assert command("verify", tmp_path)["ok"]


@needs_blood
def test_verify_rejects_a_mistake_of_the_generator(tmp_path, monkeypatch):
    (tmp_path / "m.h").write_text(HEADER)
    read = cli.read

    def wrong(*args, **options):
        reader, lib = read(*args, **options)
        lib.structs["number"].fields[0] = ("i", Scalar("u32", 4))
        return reader, lib

    monkeypatch.setattr(cli, "read", wrong)
    command("generate", tmp_path / "m.h", "--name", "m", "-o", tmp_path / "out")
    with pytest.raises(Failure) as e:
        command("verify", tmp_path / "out")
    assert (e.value.code, e.value.error) == (1, "struct layouts differ from C"), e.value.details
