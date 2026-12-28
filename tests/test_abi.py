"""What `verify` says about function signatures."""

import pytest
from test_cli import cli, generated, needs_blood

from blood_bindgen import abi, probes, target, verify, wrap
from blood_bindgen.model import Function, Library, Param, Record, Scalar, Struct


def test_parts_of_a_struct_must_hold_its_data():
    needs = ((0, 0), [(6, 0)])
    assert abi.same(("void", ["i48"]), ("void", ["i64"]), needs)
    assert not abi.same(("void", ["i32"]), ("void", ["i64"]), needs)  # too narrow for six bytes
    assert not abi.same(("void", ["double"]), ("void", ["i64"]), needs)  # another kind of register
    assert not abi.same(("void", ["i32"]), ("void", ["i64"]))  # not a struct


@pytest.mark.parametrize("registers, need, right", [(5, (8, 0), False), (6, (8, 0), True), (6, (8, 8), False)])
def test_a_small_struct_may_be_spelled_in_two_ways_only_on_the_stack(registers, need, right):
    """A struct of over eight bytes, or what is no struct, is never one integer there."""
    before = ["i32"] * registers
    needs = ((0, 0), [(0, 0)] * registers + [need])
    assert abi.same(("void", [*before, "ptr byval align 8"]), ("void", [*before, "i64"]), needs) == right
    assert not abi.same(("void", [*before, "ptr byval align 8"]), ("void", [*before, "i64"]))  # no struct


def test_how_arm64_clang_spells_what_blood_does():
    """clang's IR of an HFA, a `bool`, a large struct and an `__asm__` name, against Blood's."""
    clang = (
        'target triple = "arm64-apple-macosx15.0.0"\n'
        "%struct.f4 = type { %struct.two, [2 x float] }\n%struct.two = type { float, float }\n"
        'declare %struct.f4 @"\\01_scale"([4 x float] alignstack(8), i1 noundef, ptr noundef align 8) #0\n'
    )
    blood = 'target triple = "aarch64-apple-darwin"\ndeclare [4 x float] @scale([4 x float], i8, ptr noalias align 8)\n'
    assert abi.declarations(clang) == abi.declarations(blood)


def test_arm64_accepts_no_other_width_for_a_struct(monkeypatch):
    pair = Struct("p", "struct p", 4, 2, [("a", Scalar("i16", 2)), ("b", Scalar("i16", 2))])
    lib = Library(structs={"p": pair})
    f = Function("f", "f", [Param("x", "move", Record("p"))], None)
    for triple, need in (("x86_64-pc-linux-gnu", (4, 0)), ("aarch64-unknown-linux-gnu", (0, 0))):
        monkeypatch.setattr(target, "triple", lambda t=triple: t)
        assert verify.needs(lib, f) == ((0, 0), [need])


def test_definitions_with_an_asm_name_on_apple(monkeypatch):
    ir = '@"\\01_y" = global i32 1\ndefine void @"\\01_g"() {\n'
    monkeypatch.setattr(probes, "compile_c", lambda *a: ir)
    assert wrap.defined("h.h", []) == ["_y", "_g"]


@pytest.mark.parametrize(
    "triple, symbol, flags",
    [
        ("x86_64-pc-linux-gnu", "_f", ["-march=x86-64-v3"]),
        ("aarch64-unknown-linux-gnu", "_f", []),
        ("arm64-apple-darwin24.0.0", "f", []),
    ],
)
def test_platform(triple, symbol, flags, monkeypatch):
    monkeypatch.setattr(target, "triple", lambda: triple)
    assert (target.symbol("_f"), target.codegen_flags()) == (symbol, flags)
    assert (target.symbol("f") is None) == ("apple" in triple)


@needs_blood
def test_functions_named_like_those_of_the_runtime(tmp_path):
    _, skipped = generated("double free(double x);\ndouble memcmp(double x);\ndouble strtod(double x);\n", tmp_path)
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, skipped) == (0, {}), out


@needs_blood
def test_two_names_of_one_symbol_each_match_their_own_declaration(tmp_path):
    """glibc does this: `pthread_mutexattr_getrobust_np` is `__asm__` of `pthread_mutexattr_getrobust`."""
    prefix = '"_" ' if target.apple() else ""
    _, skipped = generated(
        f'int get(const int *a);\nint get_np(int *a) __asm__({prefix}"get");\n'
        f'int twice(int a);\ndouble twice_double(double a) __asm__({prefix}"twice");\n'
        f'int say(const char *f);\nint say_more(const char *f, ...) __asm__({prefix}"say");\n',
        tmp_path,
    )
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out.get("functions_checked"), skipped) == (0, 5, {"say_more": "variadic"}), out
