"""Mistakes that `verify` once accepted, found by altering bindings and the model behind them."""

import shutil
from dataclasses import replace

import pytest
from test_cli import edit, needs_blood

from blood_bindgen import cli, probes
from blood_bindgen.model import Address, Array, Failure, Pointer, Record, Scalar, Struct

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
    edit(tmp_path / file, good, bad, 1)
    with pytest.raises(Failure) as e:
        command("verify", tmp_path)
    assert (e.value.code, e.value.error) == (1, "the package is not what generate writes")


@needs_blood
def test_comments_may_change(package, tmp_path):
    shutil.copytree(package, tmp_path, dirs_exist_ok=True)
    edit(tmp_path / BINDINGS, "pub const LIMIT", "/// Added by hand.\npub const LIMIT")
    assert command("verify", tmp_path)["ok"]


DECLARATIONS = """
typedef struct { long a, b; } l2;
typedef struct { unsigned long a, b; } u2;
typedef struct { unsigned char flag; } flags;
typedef struct { long x; } wide;
typedef struct { unsigned char on; } lone;
extern unsigned char level;
union number { int i; float f; };
void count(int n);
void seventh(int a, int b, int c, int d, int e, int f, l2 g);
void use(u2 x);
void byte(unsigned char x);
void write(int *out);
void three(const int sizes[3]);
void hold(flags *f, wide *w, union number *n);
static inline void inlined(int n) {}
"""


def retype(name, type, how=None):
    """A generator that gets the last parameter of one function wrong."""

    def mutate(lib):
        f = next(f for f in lib.functions if f.name == name)
        p = f.params[-1]
        f.params[-1] = replace(p, type=type, how=how or p.how)

    return mutate


def refield(name, type):
    def mutate(lib):
        lib.structs[name].fields[0] = (lib.structs[name].fields[0][0], type)

    return mutate


SECOND_WAY = "the declarations differ from the header"


@needs_blood
@pytest.mark.parametrize(
    "mutate, error",
    [
        (retype("count", Scalar("u32", 4)), SECOND_WAY),
        (retype("count", Scalar("f64", 8)), "function signatures differ from C"),
        (retype("seventh", Record("u2")), SECOND_WAY),
        (retype("byte", Scalar("bool", 1)), SECOND_WAY),
        (retype("write", Scalar("i32", 4), "slice"), SECOND_WAY),
        (retype("three", Pointer(True, Scalar("u32", 4))), SECOND_WAY),
        (retype("three", Pointer(False, Scalar("i32", 4))), SECOND_WAY),
        (retype("inlined", Scalar("u32", 4)), SECOND_WAY),
        (retype("set_level", Scalar("bool", 1)), SECOND_WAY),
        (refield("flags", Scalar("bool", 1)), SECOND_WAY),
        (refield("lone", Scalar("bool", 1)), SECOND_WAY),
        (refield("wide", Address()), SECOND_WAY),
        (refield("number", Scalar("u32", 4)), "struct layouts differ from C"),
    ],
    ids=[
        "sign",
        "register",
        "struct",
        "bool",
        "lent",
        "array",
        "const",
        "wrapper",
        "variable",
        "flag",
        "unused",
        "address",
        "union",
    ],
)
def test_verify_rejects_a_mistake_of_the_generator(mutate, error, tmp_path, monkeypatch):
    (tmp_path / "m.h").write_text(DECLARATIONS)
    read = cli.read

    def wrong(*args, **options):
        reader, lib = read(*args, **options)
        mutate(lib)
        return reader, lib

    monkeypatch.setattr(cli, "read", wrong)
    command("generate", tmp_path / "m.h", "--name", "m", "--wrap", "-o", tmp_path / "out")
    with pytest.raises(Failure) as e:
        command("verify", tmp_path / "out")
    assert (e.value.code, e.value.error) == (1, error), e.value.details


def test_probe_values_tell_members_apart():
    fields = [(f"f{i}", Scalar("u32", 4)) for i in range(300)]
    fields += [("x", Scalar("f32", 4)), ("y", Scalar("f64", 8)), ("long", Array(Scalar("u8", 1), 9))]
    struct = Struct("s", "struct s", 0, 1, fields)
    values = {probes.member_of(path): value for path, _, _, value in probes.cases({"s": struct}, struct)[0]}
    assert len({v for name, v in values.items() if name.startswith(".f")}) == 300
    assert all(v < 0 and v != int(v) for v in (values[".x"], values[".y"]))
    assert ".long[4]" in values
