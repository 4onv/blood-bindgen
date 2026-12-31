"""Constant expressions: each value here is the one that Blood gives, and the last tests ask Blood for them."""

import struct
import subprocess
import time

import pytest
from test_cli import needs_blood

from blood_bindgen import source
from blood_bindgen.check import check

PRELUDE = """
pub struct Point { x: i32, width: f32 }

pub enum Shape { Dot, Line }

const MASK: u8 = 0xF0
const LOW: i32 = -5
const ROW: [u16; 3] = [7, 8, 9]
const AT: Point = Point { width: 0.1, x: LOW }
const KIND: Shape = Shape.Line
"""
VALUES = [
    # The type of a literal is that of its place.
    ("u32", "~0 / 2", 0x7FFFFFFF),
    ("f32", "1e8 + 1.0 - 1e8", 0.0),
    ("u8", "~0xF0", 15),
    ("u8", "'z' - 'a'", 25),
    ("u32", "(~MASK).to_u32()", 15),
    ("u32", "{ let m: u8 = 0xF0; (~m).to_u32() }", 15),
    ("i32", "{ let a = 1u8; let b = a + 1; b.to_i32() }", 2),
    ("u64", "(~{ 1.5f32.to_bits() }).to_u64()", 0xC03FFFFF),
    ("i32", "match LOW { -5 => 1, _ => 2 }", 1),
    ("i32", "match KIND { Shape.Dot => 1, Shape.Line => 2 }", 2),
    ("i32", "AT.x + ROW[1].to_i32()", 3),
    ("i32", "(1i32, (2i32, 3i32)).1.0", 2),
    ("i32", "[[1i32, 2i32], [3i32, 4i32]][1][0]", 3),
    # The width of an integer.
    ("u32", "(200u8 << 1).to_u32()", 144),
    ("i32", "1 << 31", -(2**31)),
    ("u8", "(0xFFu8 << 4u8) >> 4u8", 15),
    ("u8", "1u8.leading_zeros()", 7),
    ("u64", "16u64.trailing_zeros()", 4),
    ("u32", "(~1u8.leading_zeros()).to_u32()", 248),
    ("bool", "1u8 < 256u32", True),
    ("bool", "1u32 << 3u32 == 8u32", True),
    ("i32", "std.num.max((2i32 + 3i32) * 2i32, LOW)", 10),
    # Floats are rounded once, and to the type that they have at each step.
    ("f64", "1.0f32.to_f64() / 3.0", 1 / 3),
    ("f32", "9007199791611905i64.to_f32()", 9007200328482816.0),
    ("f64", "0.1f64.fma(10.0f64, -1.0f64)", 2**-54),
    ("bool", "0.1f32 + 0.2f32 == 0.3f32", True),
    ("f64", "(-0.5f64).ceil()", -0.0),
    ("f64", "(0.0f64).min(-0.0f64)", -0.0),
    ("f64", "(-0.0f64).max(0.0f64)", 0.0),
    ("bool", "(0.0f64 / 0.0f64).min(1.0f64).is_nan()", False),
    ("u32", "-1.0f32.to_bits() & 0xFFFFFFFFu32", 0xBF800000),
    ("u32", "7u32 - 1.0f32.to_bits() % 5u32", 6),
    # `|` goes on with the line before, and so does a minus with a space after it.
    ("i32", "1\n    | 2", 3),
    ("i32", "5\n    - 2", 3),
]
REFUSED = [
    ("bool", "200u8 + 100u8 == 300"),
    ("i32", "(100i8 + 100i8).to_i32()"),
    ("i32", "(200u8 * 2u8).to_i32()"),
    ("i32", "std.i32.MIN % -1"),
    ("i32", "1i32 << 2u8"),
    ("u32", "1u32 << 32u32"),
    ("u32", "1u8.leading_zeros()"),
    ("u16", "ROW[3]"),
    ("u8", "10u8.saturating_sub(20)"),
    ("u8", "MASK.to_u8()"),
    ("str", '"\\X41"'),
    ("i32", "match 3i32 { 1 => 1 }"),
]


def written(rows) -> str:
    return PRELUDE + "".join(f"const C{i}: {row[0]} = {row[1]};\n" for i, row in enumerate(rows))


def values(text: str) -> dict:
    return {c.name: c.value for c in source.constants([text])}


def same(a, b) -> bool:
    if isinstance(b, float):
        return isinstance(a, float) and struct.pack("d", a) == struct.pack("d", b)
    return a is not None and a == b


@pytest.mark.parametrize("kind, expr, value", VALUES)
def test_the_value_of_blood(kind, expr, value):
    got = values(written([(kind, expr)]))["C0"]
    assert same(got, value), got


@pytest.mark.parametrize("kind, expr", REFUSED)
def test_what_blood_refuses_has_no_value(kind, expr):
    assert values(written([(kind, expr)]))["C0"] is None


@pytest.mark.parametrize(
    "expr",
    [
        "f(1i32)",
        "1i32 +",
        "1i32 2i32",
        "(1i32",
        "NOBODY",
        "AT.y",
        "ROW.0",
        "match LOW { n => 1 }",
        "if true { 1 }",
        "{ let a = 1; a; 2 }",
        "1i32 + 1u32",
        "-MASK",
        "Point { x: 1 }.x",
        "{ 1i32\n    -2 }",
    ],
)
def test_what_is_not_understood_has_no_value(expr):
    assert values(written([("i32", expr)])).get("C0") is None


def test_a_name_means_the_constant_of_its_namespace():
    got = source.constants(
        [
            "namespace s.a\nconst SIZE: i32 = 1\n",
            "const LATE: i32 = 100\n",
            "namespace s\nconst SIZE: i32 = 5\nconst TOTAL: i32 = SIZE + 10\nconst FAR: i32 = s.a.SIZE\n"
            "// const TOTAL: i32 = 0\nconst EARLY: i32 = LATE\nconst LATE: i32 = 1\n",
        ]
    )
    assert [(c.name, c.value) for c in got] == [
        ("SIZE", 1),
        ("LATE", 100),
        ("SIZE", 5),
        ("TOTAL", 15),
        ("FAR", 1),
        ("EARLY", None),
        ("LATE", 1),
    ]


def test_a_function_that_blood_computes_itself_is_not_compared(tmp_path):
    """sinh(2) is 3.6268604078470186 in Blood, and 3.626860407847019 in most C libraries."""
    (tmp_path / "m.h").write_text("#define S 3.626860407847019\n#define T 4.626860407847019\n#define ZERO 0.0\n")
    text = "const S: f64 = 2.0f64.sinh()\nconst T: f64 = S + 1.0\nconst ZERO: f64 = 0.0f64.sinh()\n"
    (tmp_path / "m.blood").write_text(text)
    out = check(str(tmp_path / "m.h"), [str(tmp_path / "m.blood")], [], [], [], [])
    assert [e["constant"] for e in out["unchecked"]] == ["S", "T"], out
    assert ([e["constant"] for e in out["correct"]], out["incorrect"]) == (["ZERO"], [])


def test_a_variant_is_not_a_string():
    assert values(PRELUDE)["KIND"] is None


@pytest.mark.parametrize(
    "expr", ["9" * 200_000, "(" * 50_000, "1 + " * 50_000 + "1", "{ let a = " * 2000, "-" * 50_000 + "1"]
)
def test_a_huge_constant_does_not_stop_check(expr):
    start = time.process_time()
    assert values(f"const BIG: i64 = {expr}\nconst NEXT: i64 = 2\n")["BIG"] in (None, 50_001)
    assert time.process_time() - start < 5


def blood(tmp_path, text: str, *command: str) -> str:
    (tmp_path / "src").mkdir()
    (tmp_path / "src/values.blood").write_text("namespace values\n" + text)
    (tmp_path / "package.blood").write_text('Package {\n    name: "values"\n    version: "0.0.1"\n}\n')
    r = subprocess.run(["blood", "--db", ".store", *command], cwd=tmp_path, capture_output=True, text=True)
    return f"{r.returncode}\n{r.stdout}{r.stderr}"


def literal(kind: str, value) -> str:
    if kind in ("f32", "f64"):
        return f"{int.from_bytes(struct.pack('>f' if kind == 'f32' else '>d', value))}u{kind[1:]}"
    return str(value).lower() if kind == "bool" else f"({value}{kind})"


@needs_blood
def test_blood_has_these_values(tmp_path):
    lines = [
        f"    assert C{i}{'.to_bits()' if kind[0] == 'f' else ''} == {literal(kind, value)}\n"
        for i, (kind, _, value) in enumerate(VALUES)
    ]
    out = blood(tmp_path, f'{written(VALUES)}\ntest "values" {{\n{"".join(lines)}}}\n', "test")
    assert out.startswith("0\n"), out


@needs_blood
@pytest.mark.parametrize("kind, expr", REFUSED)
def test_blood_refuses_these(kind, expr, tmp_path):
    out = blood(tmp_path, written([(kind, expr)]) + 'test "value" {\n    assert C0 == C0\n}\n', "test")
    assert not out.startswith("0\n") and "C0" in out, out
