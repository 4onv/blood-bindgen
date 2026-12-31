"""What `source.constants` reads is what Blood 0.0.25 computes.

Each line is a Blood file. The comment has the value of `X`, or `refused` if Blood does not compile it: then there is no
value to compare with C. `test_blood_agrees` asks Blood for all of them.
"""

import ast
import math
import re
import struct
import subprocess
import sys

import pytest
from test_cli import needs_blood

from blood_bindgen import source

CORRECT = r"""
const X: i8 = -128  // -128
const X: u8 = 0b1010_1010  // 170
const X: i16 = -0x8000  // -32768
const X: u16 = 0o177777  // 65535
const X: i32 = 010  // 10
const X: u32 = 0xFFFF_FFFF  // 4294967295
const X: i64 = -9223372036854775808  // -9223372036854775808
const X: u64 = 18_446_744_073_709_551_615  // 18446744073709551615
const X: i32 = (2 + 3) * 4 - 10 / 3 % 2  // 19
const X: i32 = 100 / 10 / 5 - 10 - 5  // -13
const X: i32 = -7 / 2  // -3
const X: i32 = 7 / -2  // -3
const X: i32 = -7 % 3  // -1
const X: i32 = 7 % -3  // 1
const X: i32 = -(7 % 3)  // -1
const X: i32 = 2 - -2  // 4
const X: i32 = 1 | 2 ^ 3 & 4  // 3
const X: i32 = 1 << 2 + 1  // 8
const X: i32 = -8 >> 1  // -4
const X: u32 = 0x80000000 >> 31  // 1
const X: u64 = 1u64 << 63  // 9223372036854775808
const X: u32 = 0xF0 | 0x0F & ~0x3  // 252
const X: u8 = ~0x0Fu8  // 240
const X: i32 = ~5  // -6
const X: i32 = -2147483648i32  // -2147483648
const X: i32 = std.i32.MIN + 1  // -2147483647
const X: i64 = std.i32.MAX.to_i64() + 1  // 2147483648
const X: u8 = 200u8.wrapping_add(100)  // 44
const X: i8 = (-128i8).wrapping_sub(1)  // 127
const X: i32 = std.i32.MAX.wrapping_mul(3)  // 2147483645
const X: i8 = (-128i8).wrapping_neg()  // -128
const X: u8 = 200u8.saturating_add(100)  // 255
const X: u32 = 10u32.saturating_sub(20)  // 0
const X: i8 = (-100i8).saturating_mul(2)  // -128
const X: u8 = 0x81u8.rotate_left(9)  // 3
const X: i8 = (-127i8).rotate_right(1)  // -64
const X: u32 = 0x12345678u32.swap_bytes()  // 2018915346
const X: i16 = 1i16.reverse_bits()  // -32768
const X: u8 = 255u8.popcount()  // 8
const X: u32 = 8u32.leading_zeros()  // 28
const X: u32 = 0u32.trailing_zeros()  // 32
const X: i32 = (-5i32).abs()  // 5
const X: i32 = -5i32.abs()  // 5
const X: i32 = -(5i32).abs()  // -5
const X: u32 = (-5i32).unsigned_abs()  // 5
const X: i32 = std.num.clamp(9i32, 0i32, 5i32)  // 5
const X: i32 = std.num.max(3i32, std.num.min(9i32, 7i32))  // 7
const X: u8 = 300i32.to_u8()  // 44
const X: i32 = 200u8.to_i8().to_i32()  // -56
const X: u64 = (-1i32).to_u64()  // 18446744073709551615
const X: u32 = (-1i64).to_u32()  // 4294967295
const X: i32 = 2.9f32.to_i32() + 1  // 3
const X: i32 = -1.5f64.to_i32()  // -1
const X: i32 = -(1.5f64).to_i32()  // -1
const X: f64 = (7u32 / 2).to_f64()  // 3.0
const X: f32 = 16777217u32.to_f32()  // 16777216.0
const X: f64 = 9007199254740993u64.to_f64()  // 9007199254740992.0
const X: f32 = 1.0000000596046448f64.to_f32()  // 1.0
const X: f64 = 0.1f32.to_f64()  // 0.10000000149011612
const X: u32 = 1.5f32.to_bits()  // 1069547520
const X: u64 = (-0.0f64).to_bits()  // 9223372036854775808
const X: u32 = (0.1f32 + 0.2f32).to_bits()  // 1050253722
const X: f32 = std.f32.from_bits(0x3f800000u32)  // 1.0
const X: f64 = std.f64.from_bits(0x7ff8000000000001u64)  // nan
const X: f64 = -0.0  // -0.0
const X: f64 = -(0.0)  // -0.0
const X: f64 = 0.0 * -1.0  // -0.0
const X: f64 = -0.0 + 0.0  // 0.0
const X: f64 = 0.1 + 0.2  // 0.30000000000000004
const X: f32 = 0.1f32 + 0.2f32  // 0.30000001192092896
const X: f32 = 0.1f32 * 3.0  // 0.30000001192092896
const X: f32 = 16777217.0  // 16777216.0
const X: f64 = 1.7976931348623157e308  // 1.7976931348623157e+308
const X: f64 = 5e-324  // 5e-324
const X: f64 = -5.5 % 2.0  // -1.5
const X: f64 = 1.0 / 3.0  // 0.3333333333333333
const X: f64 = std.f64.PI / 180.0  // 0.017453292519943295
const X: f32 = std.f32.MAX  // 3.4028234663852886e+38
const X: f64 = 2.5f64.round()  // 3.0
const X: f64 = 2.5f64.round_ties_even()  // 2.0
const X: f64 = (-0.4f64).round()  // -0.0
const X: f64 = -1.9f64.ceil()  // -1.0
const X: f64 = -(1.9f64).ceil()  // -2.0
const X: f64 = 2.0f64.sqrt()  // 1.4142135623730951
const X: f64 = 3.0f64.hypot(4.0)  // 5.0
const X: f64 = 1.0f64.copysign(-0.0)  // -1.0
const X: f64 = (-5.5f64).rem_euclid(2.0)  // 0.5
const X: bool = 1i32 | 2 == 3  // true
const X: bool = true || false && false  // true
const X: bool = !true == false  // true
const X: bool = -1i32 < 0  // true
const X: bool = 5u8 < 300u16  // true
const X: bool = 200u8 == 200u64  // true
const X: bool = 0.1f64 + 0.2f64 == 0.3f64  // false
const X: bool = std.f64.NAN != std.f64.NAN  // true
const X: bool = std.f64.INFINITY > std.f64.MAX  // true
const X: bool = (0.0f64 / 0.0).is_nan()  // true
const X: i32 = if 1i32 > 2 { 1 } else if true { 2 } else { 3 }  // 2
const X: i32 = (if false { 1 } else { 2 }) + 3  // 5
const X: i32 = 1 + if false { 1 } else { 2 } * 3  // 7
const X: i32 = match 5i32 { 1i32 | 5i32 => 7, _ => 2 }  // 7
const X: i32 = match -5i32 { 5i32 => 1, -5i32 => 3, _ => 2 }  // 3
const X: i32 = match 2i32 > 1 { true => 10, false => 20 }  // 10
const X: i32 = match "a\x62" { "ab" => 1, _ => 2 }  // 1
const X: i32 = { let a: i32 = 5; let a = a + 1; a * 2 }  // 12
const X: f32 = { let a = 0.1f32; let b = 0.2f32; a + b }  // 0.30000001192092896
const X: u64 = "é\n\u{1F600}$$".len()  // 8
const X: str = "q\"\\\t\0\x41\u{e9}$$"  // 'q"\\\t\x00A\xe9$'
const X: str = r"a\n$b"  // 'a\\n$b'
const X: str = r#"a"b"#  // 'a"b'
const A: str = "é"; const X: u64 = A.len()  // 2
const A: i32 = -5; const X: i32 = -A.abs()  // -5
const A: i32 = -5; const X: i32 = - A  // 5
const A: u8 = 0x0F; const X: u32 = (~A).to_u32()  // 240
const A: u32 = 1 << 0; const B: u32 = 1 << 1; const X: u32 = A | B  // 3
const A: f32 = 0.1; const B: f32 = 0.2; const X: f32 = A + B  // 0.30000001192092896
const A: [i32; 3] = [1, -2, 3]; const X: i32 = -A[1 + 1]  // -3
const A: [i32; 3] = [1, -2, 3]; const X: i32 = -A[1].abs()  // -2
const A: [i32; 3] = [7; 3]; const X: i32 = A[2]  // 7
const A: [i32; 3] = [1, 2, 3]; const X: u64 = A.len()  // 3
const X: i32 = [1i32, 2i32, 3i32][1]  // 2
const A: (f64, i32) = (0.1, -2); const X: i32 = -A.1.abs()  // -2
const X: i32 = (1i32, 2i32).1  // 2
struct P { x: i32, y: i32 } const A: P = P { x: 1, y: 2 }; const X: i32 = A.x - A.y  // -1
struct P { x: i32, y: i32 } const X: i32 = P { x: 1, y: 2 }.y  // 2
@repr(i32) enum E { A, B } const X: i32 = match E.B { E.A => 1i32, E.B => 2i32 }  // 2
const X: u8 = 256  // refused
const X: u8 = -1  // refused
const X: i32 = 0xFFFFFFFF  // refused
const X: i32 = 2147483648  // refused
const X: i32 = 5u8  // refused
const X: i32 = 1.5  // refused
const X: u8 = 200u8 + 100u8  // refused
const X: i32 = 1 / 0  // refused
const X: i32 = std.i32.MIN.abs()  // refused
const X: u32 = 1 << 32  // refused
const X: u32 = 1u32 + 1u64  // refused
const X: i32 = 1 +  // refused
const X: f64 = .5  // refused
const A: [i32; 3] = [1, 2, 3]; const X: i32 = A[3]  // refused
const X: str = "\q"  // refused
const X: str = "\u{110000}"  // refused
"""

# What is wrong today. Each group is one mistake: remove it from here, into CORRECT, when it is fixed.
WRONG = {
    "f32 arithmetic is done in f64 and rounded once": r"""
const X: f32 = 0.5 - 0.3  // 0.19999998807907104
const X: f32 = 0.1 * 100.25  // 10.02500057220459
const X: f32 = 3.7 % 0.3  // 0.09999990463256836
const X: f32 = -(16777217.0 + 0.3)  // -16777216.0
const X: f32 = 1.5 * 1e-40  // 1.499991915167214e-40
""",
    "an integer keeps the bits that its type drops": r"""
const X: u8 = (0xFFu8 << 4u8) >> 4u8  // 15
const X: u32 = 0xFFFF_FFFF << 8 >> 8  // 16777215
const A: i32 = 0xFF; const X: i32 = (A << 24) >> 24  // -1
const X: u16 = (0x16u8 << 4).to_u16()  // 96
const X: bool = (11i8 << 7i8) < 12  // true
const X: u8 = { let a = 200u8; (a << 1) >> 1 }  // 72
""",
    "`~` on a literal without a suffix is negative": r"""
const X: u8 = ~0 / 2  // 127
const X: u32 = ~6 / 209i64.to_u32()  // 20550082
const A: u32 = 0xFFFF_FFFF; const X: bool = A == ~0  // true
const X: bool = 21845u16 / 34 > ~15  // false
const X: bool = { let a = 200u8; ~a == 55 }  // true
""",
    "a minus before a constant joins its value": r"""
const X: i32 = -std.i32.MAX.abs()  // -2147483647
const X: f64 = -std.f64.MAX.abs()  // -1.7976931348623157e+308
const X: i32 = -std.num.max(3i32, 4i32).abs()  // -4
struct P { x: i32 } const A: P = P { x: 5 }; const X: i32 = -A.x.abs()  // -5
""",
    "the sign of zero is lost": r"""
const X: f64 = (-0.5f64).ceil()  // -0.0
const X: f64 = (-0.5f64).trunc()  // -0.0
const X: f32 = (-0.0f32).floor()  // -0.0
const X: f64 = (-0.0f64).fract()  // 0.0
const X: f64 = (-0.0f64).max(0.0)  // 0.0
const X: f64 = 0.0f64.min(-0.0)  // -0.0
""",
    "an integer is rounded to f64 before f32": r"""
const X: f32 = 9007199791611905u64.to_f32()  // 9007200328482816.0
const X: f32 = 9007199791611905i64.to_f32()  // 9007200328482816.0
""",
    "Python's math is not Blood's: the last bit differs": r"""
const X: f32 = 0.3f32.exp()  // 1.3498587608337402
const X: f64 = 0.5f64.exp2()  // 1.414213562373095
const X: f64 = 0.5f64.cbrt()  // 0.7937005259840997
const X: f64 = 0.5f64.pow(0.3)  // 0.8122523963562355
const X: f64 = (-3.7f64).lerp(0.0, -2.5)  // -12.950000000000001
""",
    "a trap inside the expression is ignored": r"""
const X: u32 = (0u8 - 5u8).to_u32()  // refused
const X: i32 = (200u8 + 100u8).to_i32()  // refused
const X: i32 = (1 << 31) - 1  // refused
const X: i32 = 0 - 2147483648  // refused
const X: i32 = -7i32 >> 42  // refused
const X: i16 = -32768i16 % -1i16  // refused
const X: i32 = { let a = 200u8; let b = 100u8; (a + b).to_i32() }  // refused
""",
    "Blood has no such method, operator or literal": r"""
const X: i32 = 300 as i32  // refused
const X: i32 = +5  // refused
const X: i32 = 0xff_  // refused
const X: i32 = 1_  // refused
const X: f64 = 0x1.8p1  // refused
const X: u32 = 8u8.leading_zeros()  // refused
const X: u32 = 8i32.trailing_zeros()  // refused
const X: i16 = 1i16.swap_bytes()  // refused
const X: u8 = (-128i8).unsigned_abs()  // refused
const X: u8 = 10u8.saturating_sub(20)  // refused
const X: str = "\xff"  // refused
const X: str = "\X41"  // refused
const X: str = "\u{d800}"  // refused
""",
    "Blood does not mix these types": r"""
const X: i32 = true  // refused
const X: f64 = 1 / 3  // refused
const X: f32 = 7  // refused
const X: i32 = 1i32 == 1  // refused
const X: i32 = 1f64  // refused
const X: u8 = 1i32.to_u8().to_u8()  // refused
const X: u32 = 1u32 << 4u64  // refused
const X: bool = 1i32 < 2i64  // refused
const X: bool = 1 == 1  // refused
const X: bool = ~0 == 255u8  // refused
const X: f64 = 1e400  // refused
""",
    "it is not read: `check` leaves it unchecked": r"""
const X: u32 = 'a'  // 97
const X: u16 = '\\'  // 92
const X: u32 = A | 2; const A: u32 = 1  // 3
const X: u32 = (std.u32.MAX_U64 - 1).to_u32()  // 4294967294
const X: str = "from $5"  // 'from $5'
const X: str = ("a")  // 'a'
const X: u32 = ~0  // 4294967295
const X: i32 = 1 << 31  // -2147483648
const X: u8 = 8u8.leading_zeros()  // 4
const X: i32 = match 5i32 { 5 => 1, _ => 2 }  // 1
const X: u8 = 300.0f64.to_u8()  // 255
const X: f64 = 1.0 / 0.0  // inf
const X: f64 = 0.0 / 0.0  // nan
const X: bool = "a" == "a"  // true
const X: bool = 1i32 < 2 == true  // true
const X: bool = 0.1f32 == 0.1  // true
const A: (i32, (i32, i32)) = (5, (6, 7)); const X: i32 = A.1.0  // 6
const X: u32 = std.u32.popcount(7)  // 3
const X: u64 = std.mem.size_of<u32>()  // 4
fn f(x: i32) -> i32 { x * 2 } const X: i32 = f(3)  // 6
""",
    "it raises an exception": r"""
const X: f64 = 10.0f64.pow(400.0)  // inf
const X: i32 = if true { 1 } else  // refused
""",
}

# Two files with the same names. In a third one of namespace `a`, X is 1.
NAMESPACES = [
    ("const W: i32 = 1", "const W: i32 = 2", "const X: i32 = W"),
    (
        "const W: P = P { x: 1 }\nstruct P { x: i32 }",
        "const W: Q = Q { x: 2 }\nstruct Q { x: i32 }",
        "const X: i32 = W.x",
    ),
]

TOO_LARGE = "const X: f32 = 1e39"
PARENTHESES = f"const X: i32 = {'(' * 120}1{')' * 120}"


def nested(depth):
    """Blood reads it at once: it is 1."""
    code = "1i32"
    for _ in range(depth):
        code = f"match ({code}) {{ 1i32 => 1i32, _ => 2i32 }}"
    return f"const X: i32 = {code}"


def cases(text):
    for line in text.strip().splitlines():
        code, value = line.rsplit("  // ", 1)
        yield code, None if value == "refused" else parse(re.search(r"const X: (\w+)", code)[1], value)


def parse(kind, value):
    if kind in ("f32", "f64"):
        return float(value)
    return value == "true" if kind == "bool" else ast.literal_eval(value)


def same(got, value):
    """1 is not 1.0, and 0.0 is not -0.0."""
    if isinstance(value, bool):
        return got in (0, 1) and bool(got) == value
    return repr(got) == repr(value)


def read(*texts):
    return next(c.value for c in source.constants(list(texts)) if c.name == "X")


FAILURES = (AssertionError, IndexError, OverflowError, RecursionError)


@pytest.mark.parametrize(
    "code, value",
    [
        *cases(CORRECT),
        *(
            pytest.param(*case, marks=pytest.mark.xfail(strict=True, raises=FAILURES, reason=reason))
            for reason, text in WRONG.items()
            for case in cases(text)
        ),
    ],
)
def test_constant(code, value):
    assert same(read(code), value)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="a name is looked up in every namespace")
@pytest.mark.parametrize("a, b, x", NAMESPACES)
def test_the_same_name_in_two_namespaces(a, b, x):
    assert read(f"namespace a\n{a}\n", f"namespace b\n{b}\n", f"namespace a\n{x}\n") in (1, None)


@pytest.mark.xfail(strict=True, raises=subprocess.TimeoutExpired, reason="each level doubles the time")
def test_nested_matches_end():
    code = f"from blood_bindgen import source; source.constants([{nested(30)!r}])"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=3)


@pytest.mark.xfail(sys.version_info < (3, 13), strict=True, reason="struct.pack('f') gave infinity, not an error")
def test_too_large_for_f32():
    assert read(TOO_LARGE) is None


@pytest.mark.xfail(strict=True, raises=RecursionError, reason="each level is several calls")
def test_nested_parentheses():
    assert read(PARENTHESES) == 1


def equals(code, value):
    """The Blood condition that X is `value`."""
    if isinstance(value, str):
        return 'X == "' + "".join(f"\\u{{{ord(c):x}}}" for c in value) + '"'
    if isinstance(value, float):
        if math.isnan(value):
            return "X.is_nan()"
        bits = struct.pack(">f" if "const X: f32" in code else ">d", value).hex()
        return f"X.to_bits() == 0x{bits}"
    return f"X == {str(value).lower()}"


def blood_test(folder, files):
    folder.mkdir()
    (folder / "package.blood").write_text('Package {\n    name: "oracle"\n    version: "0.1.0"\n}\n')
    for name, text in files.items():
        (folder / f"{name}.blood").write_text(text, encoding="utf-8")
    command = ["blood", "test", "--all-errors", "--db", folder / ".store"]
    r = subprocess.run(command, cwd=folder, capture_output=True, text=True, encoding="utf-8")
    return r.stdout + r.stderr


@needs_blood
def test_blood_agrees(tmp_path):
    every = [case for text in (CORRECT, *WRONG.values()) for case in cases(text)]
    every += [(nested(30), 1), (PARENTHESES, 1), (TOO_LARGE, None)]
    files, refused = {}, {}
    for i, (code, value) in enumerate(every):
        text = f'namespace oracle.n{i}\n{code}\ntest "x" {{ assert '
        if value is None:
            refused[f"n{i}"] = text + "X == X }\n"
        else:
            files[f"n{i}"] = text + equals(code, value) + " }\n"
    for i, (a, b, x) in enumerate(NAMESPACES):
        files[f"a{i}"] = f"namespace oracle.a{i}\n{a}\n"
        files[f"b{i}"] = f"namespace oracle.b{i}\n{b}\n"
        files[f"x{i}"] = f'namespace oracle.a{i}\n{x}\ntest "x" {{ assert X == 1 }}\n'
    out = blood_test(tmp_path / "values", files)
    assert f" passed={len(every) - len(refused) + len(NAMESPACES)} failed=0 skipped=0 refused=0" in out, out
    # Blood stops at the first kind of error that it finds: ask again without the files that it named.
    for turn in range(4):
        out = blood_test(tmp_path / f"refused{turn}", refused)
        named = set(re.findall(r"rejected .*\((?:in )?(n\d+)\.blood|rejected .* at (n\d+)\.blood", out))
        refused = {name: text for name, text in refused.items() if name not in {a or b for a, b in named}}
        if not refused:
            break
    assert not refused, out
