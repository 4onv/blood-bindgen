"""`check` compares Blood declarations that somebody wrote by hand with the C header."""

import json
import pathlib
import re
import subprocess
import sys

import pytest
from test_cli import cli, needs_blood

HEADERS = pathlib.Path(__file__).parent / "headers"
HEADER = HEADERS / "hand_written.h"

BINDINGS = """namespace hand

@repr(C) @derive(Copy)
pub struct Vector { x: f32, y: f32 }

@repr(C) @derive(Copy)
pub struct Rect { at: Vector, width: i32, height: i32, name: [u8; 8] }

@repr(transparent) @derive(Copy)
pub struct Window { priv raw: u64 }

pub extern service Hand {
    fn area(r: Rect) -> i32 = "area"
    fn grow(mut r: Rect, by: i32) = "grow"
    fn add(move a: Vector, move b: Vector) -> Vector = "add"
    fn sum(items: [f32]) -> f32 = "sum"
    fn open(title: std.ffi.CStr, mode: i32) -> Option<Window> = "window_open"
    fn close(w: Window) = "window_close"
    fn each(count: i32, done: std.ffi.CFn<fn(move Vector)>) = "each"
    fn ticks() -> std.ffi.CLong = "ticks"
}
"""


def check(tmp_path, bindings, header=HEADER, *args):
    (tmp_path / "hand.blood").write_text(bindings)
    code, out, _ = cli("check", header, tmp_path / "hand.blood", *args)
    return code, out


def names(entries):
    return [e.get("function") or e["struct"] for e in entries]


def test_correct_bindings(tmp_path):
    code, out = check(tmp_path, BINDINGS)
    assert (code, out["ok"], out["incorrect"], out["unchecked"]) == (0, True, [], []), out
    assert len(out["correct"]) == 10
    pairs = {e["struct"]: (e["c"], e["matched_by"]) for e in out["correct"] if "struct" in e}
    assert pairs == {"Vector": ("vec", "use in signatures"), "Rect": ("struct rect", "use in signatures")}


@pytest.mark.parametrize(
    "good, bad, broken",
    [
        ("by: i32", "by: i64", "Hand.grow"),
        ("by: i32", "by: u32", "Hand.grow"),
        ("by: i32", "by: f32", "Hand.grow"),
        ("by: i32)", "by: i32, extra: i32)", "Hand.grow"),
        ("fn area(r: Rect) -> i32", "fn area(r: Rect) -> bool", "Hand.area"),
        ("fn area(r: Rect)", "fn area(move r: Rect)", "Hand.area"),
        ("move a: Vector", "a: Vector", "Hand.add"),
        ("items: [f32]", "@ptr items: [f32]", "Hand.sum"),
        ("items: [f32]", "items: [f64]", "Hand.sum"),
        ("fn(move Vector)", "fn(i32)", "Hand.each"),
        ("ticks() -> std.ffi.CLong", "ticks() -> i32", "Hand.ticks"),
        ("x: f32, y: f32", "y: f32, x: f32", "Vector"),
        ("x: f32, y: f32", "x: f64, y: f32", "Vector"),
        ("width: i32, height: i32", "height: i32, width: i32", "Rect"),
        ("name: [u8; 8]", "name: [u8; 16]", "Rect"),
        ("name: [u8; 8]", "name: std.ffi.CStr", "Rect"),
    ],
)
def test_wrong_bindings(good, bad, broken, tmp_path):
    assert good in BINDINGS
    code, out = check(tmp_path, BINDINGS.replace(good, bad))
    assert code == 1 and not out["ok"], out
    assert broken in names(out["incorrect"]) and broken not in names(out["correct"]), out


@pytest.mark.parametrize(
    "good, bad, name, why",
    [
        ('= "ticks"', '= "tocks"', "Hand.ticks", "no function with the symbol tocks"),
        ("mut r: Rect", "r: Rect", "Hand.grow", "not const"),
        ("fn area(r: Rect)", "fn area(r: other.Thing)", "Hand.area", "not declared in the files given"),
        ("by: i32", "by: str", "Hand.grow", "not declared in the files given"),
        ("fn grow(mut r: Rect, by: i32)", "fn grow(mut r: Rect, by: (i32) -> i32)", "Hand.grow", "closure"),
        ("@repr(C) @derive(Copy)\npub struct Vector", "pub struct Vector", "Vector", "not @repr(C)"),
    ],
)
def test_what_cannot_be_compared_is_not_correct(good, bad, name, why, tmp_path):
    assert good in BINDINGS
    _, out = check(tmp_path, BINDINGS.replace(good, bad))
    assert name not in names(out["correct"]), out
    reasons = {e.get("function") or e["struct"]: e["why"] for e in out["unchecked"]}
    assert why in reasons[name], out


def test_an_attribute_does_not_reach_the_next_declaration(tmp_path):
    text = BINDINGS.replace("@repr(C) @derive(Copy)\npub struct Vector", "@repr(C)\nenum E { A }\npub struct Vector")
    _, out = check(tmp_path, text)
    assert "Vector" not in names(out["correct"])


def test_struct_pairs_can_be_chosen(tmp_path):
    lone = "@repr(C) pub struct Thing { a: f32, b: f32 }"
    _, out = check(tmp_path, lone)
    assert names(out["unchecked"]) == ["Thing"] and "--struct" in out["unchecked"][0]["why"]
    code, out = check(tmp_path, lone, HEADER, "--struct", "Thing=vec")
    assert code == 0 and out["correct"][0]["matched_by"] == "--struct", out


def test_usage_errors(tmp_path):
    assert check(tmp_path, "fn f() {}")[0] == 2
    assert check(tmp_path, BINDINGS, HEADER, "--struct", "Nothing=vec")[0] == 2
    assert cli("check", HEADER, tmp_path / "missing.blood")[0] == 2


@pytest.mark.parametrize("header", sorted(HEADERS.glob("*.h")), ids=lambda p: p.stem)
def test_generated_bindings_are_never_incorrect(header, tmp_path):
    code, _, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0
    command = [sys.executable, "-m", "blood_bindgen", "check", header, tmp_path / "src/bindings.blood"]
    out = json.loads(subprocess.run(command, capture_output=True, text=True).stdout)
    if out.get("error") == "nothing to check":
        return
    assert out["incorrect"] == [], out
    # `check` does not compare unions, nor storage, which has no C member of its own.
    if not re.search(r"\bunion\b|: \d|packed|FILE", header.read_text()):
        assert out["unchecked"] == [], out


SOURCE = """
#include <string.h>
#include "hand.h"
struct window { int mode; };
static struct window one;
int area(const struct rect *r) { return r->width * r->height; }
void grow(struct rect *r, int by) { r->width += by; }
vec add(vec a, vec b) { return (vec){a.x + b.x, a.y + b.y}; }
float sum(const float *items, size_t count) { float t = 0; while (count--) t += *items++; return t; }
window *window_open(const char *title, enum mode mode) { one.mode = mode; return strlen(title) ? &one : 0; }
void window_close(window *w) { w->mode = 0; }
void each(int count, void (*done)(vec v)) { for (int i = 0; i < count; i++) done((vec){i, 1}); }
long ticks(void) { return 42; }
"""

TESTS = """
@c_fn("hand_check_vector")
fn check_vector(move v: Vector) { assert v.y == 1.0 }

extern service Callbacks {
    @c_symbol("hand_check_vector") fn check_vector() -> std.ffi.CFn<fn(move Vector)>
}

test "the bindings that check accepts work" {
    provide { Hand, Callbacks } {
        let name: [u8; 8] = [0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8]
        let r = Rect { at: Vector { x: 0.0, y: 0.0 }, width: 2, height: 3, name: name }
        assert Hand.area(r) == 6
        Hand.grow(mut r, 2)
        assert r.width == 4
        assert Hand.add(Vector { x: 1.0, y: 2.0 }, Vector { x: 3.0, y: 4.0 }).y == 6.0
        assert Hand.sum([1.5f32, 2.0f32]) == 3.5
        let w = Hand.open(c"main", 1) ?? Window { raw: 0u64 }
        Hand.close(w)
        Hand.each(2, Callbacks.check_vector())
        assert Hand.ticks().to_i64() == 42
    }
}
"""


@needs_blood
def test_accepted_bindings_call_c(tmp_path):
    symbols = [line.split('"')[1] for line in BINDINGS.splitlines() if '= "' in line]
    listed = ", ".join(f'"{s}"' for s in [*symbols, "hand_*"])
    (tmp_path / "src").mkdir()
    (tmp_path / "native").mkdir()
    (tmp_path / "native/hand.h").write_text(HEADER.read_text())
    (tmp_path / "native/hand.c").write_text(SOURCE)
    (tmp_path / "package.blood").write_text(
        f'Package {{\n    name: "hand"\n    src: "src"\n    ffi: Ffi {{\n        symbols: [{listed}]\n'
        '        common: Link { c_sources: ["native/hand.c"] }\n    }\n}\n'
    )
    (tmp_path / "src/hand.blood").write_text(BINDINGS + TESTS)
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_const_arrays_and_your_own_types(tmp_path):
    (tmp_path / "h.h").write_text(
        "struct info { int a; long b; };\nvoid keep(void *p);\nint salt(const unsigned char k[4]);\n"
        "void text(const void *p);\nint on_event(void);\ntypedef struct obj obj;\nvoid list(const char *const *v);\n"
        "void each(int (*cb)(const struct info *p));\nvoid all(int (*cb)(obj **p));\n"
    )
    (tmp_path / "a.blood").write_text(
        """namespace a
@repr(C) struct info { a: i32, b: i32 }
@repr(C) struct mine { n: i32 }
@repr(C, union) struct either { i: i32, f: f32 }
@c_fn("on_event")
fn on_event() -> f64 { 0.0 }
@c_fn("app_row")
fn row(n: i32) -> i32 { n }
// @c_fn("nope")
@repr(transparent) struct handle { bits: u64 }
struct plain { n: i32 }
@repr(C) struct text { s: str }
extern service S {
    fn keep(mut p: info) = "keep"
    fn keep_mine(mut p: mine) = "keep"
    fn salt(@ptr k: [u8]) -> i32 = "salt"
    fn text(p: std.ffi.Ptr<std.ffi.CStr>) = "text"
    fn on_event() -> f64 = "on_event"
    fn list(@ptr v: [std.ffi.CStr]) = "list"
    fn each(cb: std.ffi.CFn<fn(mut info) -> i32>) = "each"
    fn all(cb: std.ffi.CFn<fn(mut handle) -> i32>) = "all"
    @c_symbol("app_row")
    fn getter() -> std.ffi.CFn<fn(i32) -> i32>
    fn called() -> std.ffi.CFn<fn(i32) -> i32> = "app_row"
    fn nope() -> i32 = "nope"
    fn keep_plain(mut p: plain) = "keep"
    fn keep_text(mut p: text) = "keep"
}
"""
    )
    code, out, _ = cli("check", "h.h", "a.blood", cwd=tmp_path)
    assert code == 1, out
    names = {
        kind: {e.get("function", e.get("struct")) for e in out[kind]} for kind in ("correct", "incorrect", "unchecked")
    }
    assert names == {
        "correct": {"S.keep", "S.keep_mine", "S.salt", "S.text"},
        "incorrect": {"info", "S.on_event", "S.list"},
        "unchecked": {
            "either",
            "text",
            "S.each",
            "S.all",
            "S.called",
            "S.nope",
            "S.keep_plain",
            "S.keep_text",
        },
    }
