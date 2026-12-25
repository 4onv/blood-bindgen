"""What `verify` says about function signatures."""

import pytest
from test_cli import cli, needs_blood

from blood_bindgen import abi


def test_parts_of_a_struct_must_hold_its_data():
    needs = ((0, 0), [(6, 0)])
    assert abi.same(("void", ["i48"]), ("void", ["i64"]), needs)
    assert not abi.same(("void", ["i32"]), ("void", ["i64"]), needs)  # too narrow for six bytes
    assert not abi.same(("void", ["double"]), ("void", ["i64"]), needs)  # another kind of register
    assert not abi.same(("void", ["i32"]), ("void", ["i64"]))  # not a struct


def generate(tmp_path, header):
    (tmp_path / "s.h").write_text(header)
    code, out, _ = cli("generate", "s.h", "--name", "case", "-o", "out", cwd=tmp_path)
    assert (code, out["skipped"]) == (0, {}), out


@needs_blood
def test_functions_named_like_those_of_the_runtime(tmp_path):
    generate(tmp_path, "double free(double x);\ndouble memcmp(double x);\ndouble strtod(double x);\n")
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out


@needs_blood
@pytest.mark.parametrize(
    "error, edit",
    [
        # Each name calls the other function, which has the same types.
        (
            "function signatures differ from C",
            lambda text: (
                text.replace('= "first"', "= ?").replace('= "second"', '= "first"').replace("= ?", '= "second"')
            ),
        ),
        # Nobody calls it, so Blood does not look at its types.
        (
            "bindings.blood declares what was not compared",
            lambda text: text.replace("    fn first(", '    fn ghost(x: i64) = "second"\n    fn first('),
        ),
    ],
    ids=["swapped", "added"],
)
def test_verify_rejects_a_binding_to_another_symbol(tmp_path, error, edit):
    generate(tmp_path, "int first(int x);\nint second(int x);\n")
    bindings = tmp_path / "out/src/bindings.blood"
    text = bindings.read_text()
    assert edit(text) != text
    bindings.write_text(edit(text))
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, error), out
