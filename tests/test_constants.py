"""Constants: C receives each one from Blood and compares it, and `verify` rejects a changed one."""

import json
import subprocess

import pytest
from test_cli import cli, needs_blood

HEADER = r"""
typedef unsigned char byte;
typedef short half;
#define RATIO 0.1
#define RATIO_F 0.1f
#define NAN_F __builtin_nanf("0x42")
#define TEXT "q\" \\ $x ${y}\n\tñ 😀\0z"
#define LETTER 'z'
#define BYTE ((byte)200)
#define HALF ((half)-2)
int same(double ratio, float ratio_f, float nan, const char *text, int letter, byte b, half h);
"""

SOURCE = r"""
#include <string.h>
#include "values.h"
int same(double ratio, float ratio_f, float nan, const char *text, int letter, byte b, half h) {
    float expected = NAN_F;
    return ratio == RATIO && ratio_f == RATIO_F && !memcmp(&nan, &expected, sizeof nan)
        && !memcmp(text, TEXT, sizeof TEXT) && letter == LETTER && b == BYTE && h == HALF;
}
"""

TESTS = """namespace values

test "C gets the same constants back" {
    provide { C } {
        let text: [u8] = TEXT
        let bytes: Vec<u8> = Vec.new()
        for b in text { bytes.push(b) }
        bytes.push(0u8)
        assert C.same(RATIO, RATIO_F, NAN_F, .Some(bytes), LETTER, BYTE, HALF) == 1
    }
}
"""


@pytest.fixture
def package(tmp_path):
    (tmp_path / "values.h").write_text(HEADER)
    code, out, _ = cli("generate", "values.h", "--name", "values", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    assert json.loads((tmp_path / "out/report.json").read_text())["skipped"] == []
    return tmp_path / "out"


@needs_blood
def test_c_receives_the_constants(package, tmp_path):
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    (package / "values.h").write_text(HEADER)
    (package / "values.c").write_text(SOURCE)
    manifest = package / "package.blood"
    manifest.write_text(manifest.read_text().replace("libs: []", 'c_sources: ["values.c"]'))
    bindings = package / "src/bindings.blood"
    # `const char *` is a CStr, which needs an arena. A list of bytes reaches C as the same pointer.
    text = bindings.read_text()
    assert "text: Option<std.ffi.CStr>" in text
    bindings.write_text(text.replace("text: Option<std.ffi.CStr>", "@ptr text: Option<[u8]>"))
    (package / "src/values_tests.blood").write_text(TESTS)
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=package, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


@needs_blood
@pytest.mark.parametrize(
    "good, bad",
    [
        ("0x3fb999999999999a", "0x3fb999999999999b"),
        ("0x3dcccccd", "0x3dccccce"),
        ("0x7fc00042", "0x7fc00000"),
        ("$$x", "$$X"),
        (r"\0z", "z"),
        ("LETTER: i32 = 122", "LETTER: i32 = 121"),
        ("BYTE: u8", "BYTE: i32"),
        ("HALF: i16 = -2", "HALF: i16 = 2"),
        ("pub const RATIO: f64", "pub const OTHER: f64"),
    ],
    ids=["double", "float", "nan", "dollar", "nul", "char", "type", "sign", "missing"],
)
def test_verify_rejects_a_wrong_constant(good, bad, package, tmp_path):
    bindings = package / "src/bindings.blood"
    text = bindings.read_text()
    assert good in text
    bindings.write_text(text.replace(good, bad))
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    error = "bindings.blood declares what was not compared" if "OTHER" in bad else "constants differ from C"
    assert (code, out["error"]) == (1, error), out


@needs_blood
def test_constants_have_what_c_code_gets(tmp_path, monkeypatch):
    (tmp_path / "shadow.h").write_text(
        "enum { TWO = 1, HALF = 2, SELF = 3, GROUPED = 4, GONE = 5 };\n"
        "#define TWO 2\n#define HALF 0.5\n#define SELF SELF\n#define GROUPED (GROUPED)\n"
        "#define GONE 6\n#undef GONE\n#define DAY __DATE__\n"
    )
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "0")
    code, out, _ = cli("generate", "shadow.h", "--name", "shadow", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    lines = (tmp_path / "out/src/bindings.blood").read_text().splitlines()
    assert sorted(x for x in lines if x.startswith("pub const")) == [
        "pub const GONE: u32 = 5",
        "pub const GROUPED: u32 = 4",
        "pub const HALF: f64 = std.f64.from_bits(0x3fe0000000000000u64)",
        "pub const SELF: u32 = 3",
        "pub const TWO: i32 = 2",
    ]
    assert "DAY" in (tmp_path / "out/report.json").read_text()
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
