"""`check` compares Blood declarations that somebody wrote by hand with the C header."""

import json
import pathlib
import subprocess
import sys

import pytest
from test_cli import cli, generated, needs_blood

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
    notes = {names([e])[0]: e["not_stated"] for e in out["correct"] if "not_stated" in e}
    assert notes == {f"Hand.{f}": ["Window does not say what struct window * points to"] for f in ("open", "close")}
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
    for bindings, args, error in [
        ("fn f() {}", [], "nothing to check"),
        (BINDINGS, ["--struct", "Nothing=vec"], "unknown name in --struct"),
        (BINDINGS, ["--struct", "Vector"], "invalid --struct"),
        (BINDINGS, [tmp_path / "missing.blood"], "bindings not found"),
        ("extern service S {\n    @c_symbol(f) fn f()\n}\n", [], "could not read the Blood file"),
    ]:
        code, out = check(tmp_path, bindings, HEADER, *args)
        assert (code, out["error"]) == (2, error), out


@pytest.mark.parametrize("header", sorted(HEADERS.glob("*.h")), ids=lambda p: p.stem)
def test_generated_bindings_are_never_incorrect(header, tmp_path):
    code, _, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0
    command = [sys.executable, "-m", "blood_bindgen", "check", header, tmp_path / "src/bindings.blood"]
    out = json.loads(subprocess.run(command, capture_output=True, text=True).stdout)
    if out.get("error") == "nothing to check":
        return
    assert out["incorrect"] == [], out
    if header.stem not in ("parameter_names", "top_level_clashes"):  # names that no reader could pair
        assert out["unchecked"] == [], out


HANDLE = "@repr(transparent) pub struct H { priv raw: u64 }\n"
CFN = "std.ffi.CFn<fn({})>"
OPAQUE = "@repr(C) pub struct O { priv opaque: u8 }\n"


def one(declaration):
    return f"extern service S {{\n    {declaration}\n}}\n"


def struct(name, fields, layout="C"):
    return f"@repr({layout}) pub struct {name} {{ {fields} }}\n"


def judge(tmp_path, c, blood, *args):
    """{name: (list, reason)} of every entry in the report."""
    (tmp_path / "case.h").write_text("#include <stddef.h>\n#include <stdint.h>\n" + c)
    _, out = check(tmp_path, blood, tmp_path / "case.h", *args)
    assert "error" not in out, out
    return {
        e.get("function") or e["struct"]: (kind, str(e.get("differences") or e.get("why") or ""))
        for kind in ("correct", "incorrect", "unchecked")
        for e in out[kind]
    }


@pytest.mark.parametrize(
    "c, blood, name, kind",
    [
        ("void f(double x);", HANDLE + one("fn f(x: H)"), "S.f", "incorrect"),
        ("void f(float x);", HANDLE + one("fn f(x: H)"), "S.f", "incorrect"),
        ("typedef struct { uint64_t v; } t; void f(t x);", HANDLE + one("fn f(x: H)"), "S.f", "unchecked"),
        ("enum e : uint64_t { A }; void f(enum e x);", HANDLE + one("fn f(x: H)"), "S.f", "correct"),
        (
            "typedef struct { int x, y; } s; void f(s (*cb)(void));",
            one(f"fn f(cb: {CFN.format('')[:-1]} -> i32>)"),
            "S.f",
            "incorrect",
        ),
        ("void f(int *x);", one("fn f(mut x: Option<i32>)"), "S.f", "unchecked"),
        ("void f(int x);", one("fn f(move x: i32)"), "S.f", "unchecked"),
        (
            "struct s { int x; }; void f(struct s v);",
            struct("s", "x: i32") + one("fn f(move v: Option<s>)"),
            "S.f",
            "unchecked",
        ),
        ("const int *f(void);", one("fn f() -> std.ffi.MutPtr<i32>"), "S.f", "unchecked"),
        ("void f(void (*cb)(const int *));", one(f"fn f(cb: {CFN.format('std.ffi.MutPtr<i32>')})"), "S.f", "unchecked"),
        ("void f(int *x);", one("fn f(x: std.ffi.Ptr<i32>)"), "S.f", "unchecked"),
        ("void f(const int *x);", one("fn f(x: std.ffi.MutPtr<i32>)"), "S.f", "correct"),
        ("void f(void (*cb)(void));", one("fn f(cb: i64)"), "S.f", "unchecked"),
        ("struct s { int x; }; void f(struct s *p);", one("fn f(@ptr mut p: [u8])"), "S.f", "unchecked"),
        (
            "void f(const void *p);",
            struct("w", "v: u32") + one("fn f(mut p: w)"),
            "S.f",
            "correct",
        ),  # your own struct where C takes void *
        ("void f(unsigned *p);", struct("w", "v: u32") + one("fn f(mut p: w)"), "S.f", "unchecked"),
        ("void f(long *p);", struct("w", "v: u32") + one("fn f(mut p: w)"), "S.f", "incorrect"),
        ("void f(void (*cb)(void));", one("fn f(cb: std.ffi.Ptr<()>)"), "S.f", "correct"),
        ("void f(void g(void));", one("fn f(g: std.ffi.CFn)"), "S.f", "incorrect"),
        ("void f(void g(void));", one("fn f(g: std.ffi.CFn<i32>)"), "S.f", "incorrect"),
        ("void f(void (*cb)());", one(f"fn f(cb: {CFN.format('')})"), "S.f", "unchecked"),
        ("void f(void cb());", one(f"fn f(cb: {CFN.format('i32')})"), "S.f", "unchecked"),
        ("void f(void *cb);", one(f"fn f(cb: {CFN.format('')})"), "S.f", "unchecked"),
        ("void f(void *s);", one("fn f(s: std.ffi.CStr)"), "S.f", "unchecked"),
        ("void f(const char **p);", one("fn f(p: std.ffi.Ptr<std.ffi.CStr>)"), "S.f", "incorrect"),
        ("void f(const char **p, size_t n);", one("fn f(p: [std.ffi.CStr])"), "S.f", "incorrect"),
        ("void f(const char **p);", one("fn f(mut p: std.ffi.CStr)"), "S.f", "correct"),
        ("enum e { A, MAX = 0xFFFFFFFFu }; void f(enum e x);", one("fn f(x: i32)"), "S.f", "incorrect"),
        ("enum __attribute__((packed)) e { A, B = 200 }; void f(enum e x);", one("fn f(x: i8)"), "S.f", "incorrect"),
        ("enum __attribute__((packed)) e { A, B = 200 }; void f(enum e x);", one("fn f(x: u8)"), "S.f", "correct"),
        ("__attribute__((ms_abi)) void f(int x);", one("fn f(x: i32)"), "S.f", "unchecked"),
        (
            "struct s { int x; }; void f(const struct s a[]);",
            struct("s", "x: i32") + one("fn f(a: s)"),
            "S.f",
            "correct",
        ),
        (
            "struct s { int x; }; void f(struct s a[2]);",
            struct("s", "x: i32") + one("fn f(mut a: s)"),
            "S.f",
            "incorrect",
        ),
        (
            "struct in { int a; int b; }; struct out { struct in in; };",
            struct("inn", "b: i32, a: i32") + struct("out", "in: inn"),
            "out",
            "incorrect",
        ),
        (
            "struct v { float x, y; }; struct r { struct v at; };",
            struct("r", "y: f32, x: f32"),
            "r",
            "incorrect",
        ),
        ("struct s { int foo_bar; int foobar; };", struct("s", "foo_bar: i32, foobar: i32"), "s", "correct"),
        (
            "struct in { int a; char b; }; struct o { struct in i[2]; struct in j; };",
            struct("in", "a: i32, b: i8") + struct("o", "j: in, i: [in; 2]"),
            "o",
            "incorrect",
        ),
        (
            "struct s { union { unsigned in; unsigned input; }; union { unsigned out; unsigned output; }; };",
            struct("a", "in: u32, input: u32", "C, union")
            + struct("b", "out: u32, output: u32", "C, union")
            + struct("s", "x: b, y: a"),
            "s",
            "incorrect",
        ),
        (
            "struct a; struct b; void f(struct a *x, struct b *y);",
            struct("a", "priv opaque: u8")
            + struct("b", "priv opaque: u8")
            + one("fn f(x: std.ffi.MutPtr<b>, y: std.ffi.MutPtr<a>)"),
            "S.f",
            "unchecked",
        ),
        ("struct s { int foo_bar; int foobar; };", struct("s", "foobar: i32, foo_bar: i32"), "s", "incorrect"),
        ("struct BufferSize { int w, h; };", struct("Size", "a: i32, b: i32"), "Size", "unchecked"),
        ("struct lib_color { int r, g; };", struct("color", "r: i32, g: i32"), "color", "correct"),
        ("struct FooBar { int a; }; struct foo_bar { float b; };", struct("foobar", "b: f32"), "foobar", "unchecked"),
        ("struct s { int x; };", "@repr(C)\n@inline\npub struct s { x: f32 }", "s", "incorrect"),
        ("struct s { int x; };", struct("s", "x: f32", "C, nopad"), "s", "incorrect"),
        ("struct s { int x; };", "@repr(C)\n@align(16)\npub struct s { x: i32 }", "s", "unchecked"),
        ("void f(int x);", one("fn f(x: other.i32)"), "S.f", "unchecked"),
        ("void f(int *x);", one("fn f(mut x: other.Option<i32>)"), "S.f", "unchecked"),
        ("void f(void);", "const c: char = '\"'\n" + one('fn f() = "f"') + 'const d: str = "x"', "S.f", "correct"),
        ("void f(int x);", '@target(os: "macos")\n' + one("fn f(x: f32)") + one("fn f(x: i32)"), "S.f", "correct"),
        ("struct s { int *p; };", struct("s", "p: u64"), "s", "correct"),
        ("void f(int fds[2]);", one("fn f(mut fds: i32)"), "S.f", "incorrect"),
        ("struct s { int pw_uid, pw_gid; };", struct("s", "gid: i32, uid: i32"), "s", "incorrect"),
        (
            "struct v { float x, y; }; struct c { struct v offset, target; };",
            struct("v", "y: f32, x: f32") + struct("c", "off: v, tgt: v"),
            "c",
            "incorrect",
        ),
        ("struct s { char len; char name[3]; };", struct("s", "len: [i8; 3], name: i8"), "s", "incorrect"),
        (
            "struct s { int a, __pad0, b, __pad1; };",
            struct("s", "a: i32, pad1: i32, b: i32, pad2: i32"),
            "s",
            "correct",
        ),
        ("void f(int w, int h);", one("fn f(h: i32, w: i32)"), "S.f", "unchecked"),
        ("void f(int *dest, const int *src);", one("fn f(src: u64, dest: u64)"), "S.f", "unchecked"),
        ("void f(int w, int h); void f(int, int);", one("fn f(h: i32, w: i32)"), "S.f", "unchecked"),
        (
            "typedef struct { int x; } P; typedef struct { float x; } FP; void f(const P *p);",
            struct("FP", "x: i32") + one("fn f(p: FP)"),
            "FP",
            "incorrect",
        ),
        ("union u { long a; char c[16]; };", struct("u", "data: [u64; 2]"), "u", "unchecked"),
        (
            "struct __attribute__((packed)) e { int a; int b; };",
            struct("e", "a: i32, b: i32"),
            "e",
            "unchecked",
        ),
        (
            "struct sa { short family; char data[14]; }; struct sa_in { short family; short port[7]; };"
            "void f(const struct sa *a);",
            struct("SaIn", "family: i16, port: [i16; 7]") + one("fn f(a: SaIn)"),
            "S.f",
            "unchecked",
        ),
        (
            "struct a; struct b; void f(struct a *p); void g(struct b *p);",
            HANDLE + one("fn f(p: H)\n fn g(p: H)"),
            "S.f",
            "unchecked",
        ),
        (
            "struct c { char r, g; }; struct o { struct c fg, bg; };",
            struct("c", "red: i8, green: i8") + struct("o", "bg: c, fg: c"),
            "o",
            "incorrect",
        ),
        (
            "struct v { int x, y; }; struct o { struct v lo, hi; };",
            struct("o", "hi: [i32; 2], lo: [i32; 2]"),
            "o",
            "incorrect",
        ),
        ("struct s { float m[3]; };", struct("s", "m1: f32, m2: f32, m3: f32"), "s", "correct"),
        ("__attribute__((swiftcall)) void f(float x);", one("fn f(x: f32)"), "S.f", "unchecked"),
        (
            "struct s { void (__attribute__((ms_abi)) *cb)(int); };",
            struct("s", f"cb: {CFN.format('i32')}"),
            "s",
            "unchecked",
        ),
        ("int *f(void);", one('@c_symbol("f") fn f() -> std.ffi.MutPtr<i32>'), "S.f", "unchecked"),
        ("void f(float x); void g(int x);", one('fn f(x: f32) = r"g"'), "S.f", "incorrect"),
        ("struct s { long x; };", struct("COff", "a: i32") + struct("s", "x: COff"), "s", "unchecked"),
        ("struct a; struct b; void f(struct a *p);", HANDLE.replace("H", "b") + one("fn f(p: b)"), "S.f", "unchecked"),
        ("struct s { int x; };", struct("lib.s", "x: f32"), "s", "incorrect"),
        ("void f(void *p);", HANDLE + one("fn f(mut p: H)"), "S.f", "unchecked"),
        ("#include <sys/uio.h>\nvoid f(const struct iovec *v);", one("fn f(@ptr v: [[u8]])"), "S.f", "unchecked"),
        (
            "typedef union { int *a; float *b; } u __attribute__((transparent_union)); void f(u x);",
            one("fn f(x: std.ffi.MutPtr<i32>)"),
            "S.f",
            "unchecked",
        ),
        ("void f(int x);", "@indirect " + one("fn f(x: f32)"), "S.f", "unchecked"),
        (
            "void f(int x);",
            '@target(os: "macos") priv shareable ' + one("fn f(x: f32)") + one("fn f(x: i32)"),
            "S.f",
            "correct",
        ),
        ("enum e; void f(enum e x);", one("fn f(x: i32)"), "S.f", "unchecked"),
        ("void f(_Float16 x);", one("fn f(x: f32)"), "S.f", "unchecked"),
        ("void f(void);", 'const A: str = "\nextern service X { fn f(x: f32) }\n"\n' + one("fn f()"), "S.f", "correct"),
        ("void f(void);", one("fn f()").replace("S {", "std.r#test.S {"), "std.r#test.S.f", "correct"),
        ("struct s { int x; };", "const N: usize = 1\n" + struct("s", "x: [i32; N]"), "s", "unchecked"),
        ("union u { int i; float f; };", struct("u", "i: i32, f: f32", "C, union"), "u", "correct"),
        ("union u { int i; float f; };", struct("u", "i: i32, f: i32", "C, union"), "u", "incorrect"),
        ("union u { int i; float f; };", struct("u", "f: f32, i: i32", "C, union"), "u", "unchecked"),
        ("union u { int i; float f; };", struct("u", "i: i32", "C, union"), "u", "unchecked"),
        ("union u { int i; float f; };", struct("u", "i: i32, f: f32"), "u", "incorrect"),
        ("struct u { int i; };", struct("u", "i: i32", "C, union"), "u", "incorrect"),
        (
            "struct s { int k; union { int i; float f; } v; };",
            struct("v", "i: i32, f: i32", "C, union") + struct("s", "k: i32, v: v"),
            "s",
            "incorrect",
        ),
        (
            "struct t { char c[12]; }; union u { double d; struct t t; }; void f(union u x);",
            struct("t", "c: [u8; 12]") + struct("u", "d: f64, t: t", "C, union") + one("fn f(move x: u)"),
            "S.f",
            "correct",
        ),
        ("struct s { unsigned a : 3; };", struct("s", "a: u32"), "s", "unchecked"),
        (  # a name that C has in full wins over the same name without its prefix
            "struct t { int st_mode, st_uid; }; struct s { int mode, uid; struct t stat; };",
            struct("t", "st_mode: i32, st_uid: i32") + struct("s", "mode: i32, uid: i32, stat: t"),
            "s",
            "correct",
        ),
        (  # two arrays that trade lengths
            "struct s { char nonce[12]; char pad[8]; };",
            struct("s", "nonce: [i8; 8], pad: [i8; 12]"),
            "s",
            "incorrect",
        ),
        (  # a shorter array, further on
            "struct s { int x[3]; int y[3]; };",
            struct("s", "x: [i32; 3], q: i32, y: [i32; 2]"),
            "s",
            "incorrect",
        ),
        (  # members of a flattened struct in another order
            "struct in { int g, y, len; }; struct s { struct in y; };",
            struct("s", "y_g: i32, y_y: i32, y: i32"),
            "s",
            "incorrect",
        ),
        (  # crossed members that are written flat
            "struct v { int x; }; struct s { struct v hi, lo; };",
            struct("s", "lo_x: i32, hi_x: i32"),
            "s",
            "incorrect",
        ),
        (  # defaults, with and without commas
            "struct v { float x, y; }; struct s { struct v at; unsigned char a, b; int n; };",
            struct("v", "x: f32 = 0.0\n y: f32 = -1.5")
            + struct("s", "at: v = v { x: 1.0, y: f(2, 3) }, a: u8 = 255\n pub b: u8 = 1 + 2\n n: i32 = 7"),
            "s",
            "correct",
        ),
        ("struct s { int a; float b; };", struct("s", "a: i32 = 1\n b: i32 = 2"), "s", "incorrect"),
        (  # these names look like padding, but they are values
            "struct s { int padding_left, padding_right; };",
            struct("s", "padding_right: i32, padding_left: i32"),
            "s",
            "incorrect",
        ),
        ("struct s { int pad1, x, pad2; };", struct("s", "pad2: i32, x: i32, pad1: i32"), "s", "correct"),
        ("struct s { char v[16]; };", struct("s", "v: [u8; 1_6]"), "s", "correct"),
        ("void f(int x);", "namespace other\n" + one("fn f(x: other.i32)"), "S.f", "unchecked"),
        ("void f(int x);", '@target(arch: "x86_64")\n' + one("fn f(x: f32)"), "S.f", "incorrect"),
        ("void f(void);", 'const A: str = "\\" extern service X {"\n' + one("fn f()"), "S.f", "correct"),
        ("struct s { int *p; };", struct("s", "p: Option<std.ffi.MutPtr<i32>>"), "s", "incorrect"),  # 16 bytes in Blood
        ("struct s { int n; int v[]; };", struct("s", "n: i32"), "s", "unchecked"),
        ("struct s { int k; union { int i; float f; } v; };", struct("s", "k: i32, v: i32"), "s", "unchecked"),
        ("struct s { signed char v[4]; };", struct("s", "v: [u8; 4]"), "s", "incorrect"),
        ("struct s { int x; };", struct("s<T>", "x: i32"), "s", "unchecked"),
        ("struct s { int x; };", "@repr(C) pub(crate) struct s { x: i32 }", "s", "correct"),
        ("struct s { int x; };", struct("s", "x: f32") + struct("s", "x: i32"), "s", "unchecked"),
        ("struct __attribute__((packed)) e { int a, b; };", struct("e", "b: i32, a: i32"), "e", "incorrect"),
        ("union u { int a : 3; int b; };", struct("u", "a: i32, b: i32", "C, union"), "u", "unchecked"),
        ("union u { double d; char c[8]; };", struct("u", "d: f64, c: [u8; 4]", "C, union"), "u", "incorrect"),
    ],
)
def test_verdict(c, blood, name, kind, tmp_path):
    report = judge(tmp_path, c, blood)
    assert report[name][0] == kind, report


FUNCTIONS = [
    ("struct one { unsigned n; }; struct one f(struct one x);", "fn f(x: u32) -> u32", "correct"),
    ("struct one1 { float n; }; void f(struct one1 x);", "fn f(x: i32)", "incorrect"),
    ("struct one2 { unsigned n; }; void f(struct one2 x);", "fn f(x: u64)", "incorrect"),
    ("long double f(void);", "fn f()", "incorrect"),
    ("typedef void (*any)(void); void f(any cb);", "fn f(cb: std.ffi.CFn<fn(i32) -> i32>)", "unchecked"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i32, ...mode: u32) -> i32", "correct"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i32, ... a: i64, b: f64) -> i32", "correct"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i32) -> i32", "correct"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, ...n: i32) -> i32", "incorrect"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i64, ...mode: u32) -> i32", "incorrect"),
    ("int f(const char *p, int n);", "fn f(p: std.ffi.CStr, ...n: i32) -> i32", "incorrect"),
    ("void f(int x);", '@objc("openURL:") fn f(o: u64, url: u64) -> bool', "unchecked"),  # not the C function `f`
    ("int f(void);", "fn f()", "correct"),  # it ignores the result
    ("struct big { long v[4]; }; struct big f(void);", "fn f()", "incorrect"),  # C writes this one through a pointer
    (  # the length is missing, and the closure does not hide it
        "void f(const float *v, size_t n, int rate, void (*cb)(int, void *), void *ctx);",
        "fn f(@ptr v: [f32], rate: i32, cb: (i32, std.ffi.Ctx) -> (), ctx: std.ffi.Ctx)",
        "incorrect",
    ),
    (
        "void f(const float *v, size_t n, int rate, void (*cb)(int, void *), void *ctx);",
        "fn f(v: [f32], rate: i32, cb: (i32, std.ffi.Ctx) -> (), ctx: std.ffi.Ctx)",
        "unchecked",
    ),
    ("void f(int x);", "fn f(x: std.ffi.CStr)", "incorrect"),
    ("void f(int x);", "fn f(x: std.ffi.Ptr<i32>)", "incorrect"),
    ("void f(int x);", "fn f(x: std.ffi.CFn<fn()>)", "incorrect"),
    ("void f(int x);", "fn f(x: ())", "unchecked"),
    ("void f(int x);", "fn f(@ptr x: i32)", "unchecked"),
    ("void f(int x);", "fn f(@ptr x: [i32])", "incorrect"),
    ("void f(int x);", "fn f(mut x: i32)", "incorrect"),
    ("void f(int x);", "@indirect fn f(x: i32)", "unchecked"),
    ("void f(int x);", "fn f(x: wrapper)", "unchecked"),
    ("void f(enum e x);", "fn f(x: f32)", "incorrect"),
    ("void f(struct s *p);", "fn f(p: std.ffi.MutPtr<i32>)", "incorrect"),
    ("void f(struct opaque *p);", "fn f(mut p: opaque)", "unchecked"),
    ("void f(const struct s *p);", "fn f(@ptr p: [std.ffi.CStr])", "incorrect"),
    ("void f(void *p);", "fn f(p: mine)", "unchecked"),
    ("void f(const void *p);", "fn f(@ptr p: [f32])", "unchecked"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<std.ffi.CStr>)", "unchecked"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<Missing>)", "unchecked"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<()>)", "correct"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<u8>)", "correct"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<mine>)", "correct"),
    ("void f(void (*p)(void));", "fn f(p: std.ffi.Ptr<i32>)", "unchecked"),
    ("void f(int *cb);", "fn f(cb: std.ffi.CFn<fn()>)", "incorrect"),
    ("void f(void (*cb)(int));", "fn f(cb: std.ffi.CFn<fn(i32, i32)>)", "incorrect"),
    ("void f(void (*cb)(int, ...));", "fn f(cb: std.ffi.CFn<fn(i32)>)", "incorrect"),
    ("void f(int v[]);", "fn f(v: std.ffi.MutPtr<i32>)", "unchecked"),
    ("void f(const int *p, size_t n);", "fn f(p: Option<[i32]>)", "unchecked"),
    ("void f(const int *p, int n);", "fn f(p: [i32])", "incorrect"),
    ("void f(void);", "fn f() -> i32", "incorrect"),
    ("void f(void);", "fn f(x: (i32, i32))", "unchecked"),
    ("void f();", "fn f()", "unchecked"),
    ("void f(int x, ...);", "fn f(x: i32)", "correct"),
    ("void f(int x, ...);", "fn f(x: i32, y: i32)", "incorrect" if sys.platform == "darwin" else "unchecked"),
    ("void f(int x, ...);", "fn f(x: i32, y: f64)", "incorrect"),
    ("static inline void f(void) {}", "fn f()", "incorrect"),
    ("int f(void) { return 1; }", "fn f() -> i32", "unchecked"),
]


def test_what_a_function_gets_wrong(tmp_path):
    """All in one header, with a number after each `f`."""
    c = "".join(c.replace("f(", f"f{i}(") + "\n" for i, (c, *_) in enumerate(FUNCTIONS))
    blood = "\n".join(blood.replace("f(", f"f{i}(", 1) for i, (_, blood, _) in enumerate(FUNCTIONS))
    head = "".join(struct(name, "x: i32") for name in ("s", "mine", "opaque")) + struct(
        "wrapper", "x: i32", "transparent"
    )
    report = judge(tmp_path, "struct s { int x; }; struct opaque; enum e { A };\n" + c, head + one(blood))
    for i, (*case, kind) in enumerate(FUNCTIONS):
        assert report[f"S.f{i}"][0] == kind, (case, report[f"S.f{i}"])


@pytest.mark.parametrize(
    "pointee, reason",
    [("std.ffi.CStr", "CStr"), ("Missing", "not declared in the files given")],
)
def test_unchecked_void_pointer_reports_a_reason(tmp_path, pointee, reason):
    report = judge(tmp_path, "void f(const void *p);", one(f"fn f(p: std.ffi.Ptr<{pointee}>)"))
    kind, why = report["S.f"]
    assert kind == "unchecked" and reason in why, report


def test_tags_and_typedefs_are_apart(tmp_path):
    c = "typedef struct { int x; } a; struct a { float y; }; struct o { struct in { int x; } i; }; union u { int i; };"
    blood = struct("A", "y: f32") + struct("in", "x: i32") + struct("U", "i: i32", "C, union")
    report = judge(tmp_path, c, blood, "--struct", "A=struct a", "--struct", "U=union u")
    assert {name: kind for name, (kind, _) in report.items()} == {"A": "correct", "in": "correct", "U": "correct"}


def test_a_chosen_struct_is_reported(tmp_path):
    c = "struct Flag { int a; };"
    report = judge(tmp_path, c, OPAQUE, "--struct", "O=Flag")
    assert report["O"][0] == "unchecked", report
    fake = struct("Flag", "is_opaque: u8") + one("fn f(x: std.ffi.Ptr<Flag>)")
    report = judge(tmp_path, c + " void f(const struct Flag *x);", fake)
    assert report["S.f"][0] == "incorrect", report


@pytest.mark.parametrize(
    "c",
    [
        "struct a { int x; }; struct b { float x; }; void f(const struct a *p); void g(const struct b *p);",
        "struct a { int x; }; struct b { int y; }; void f(const struct a *p); void g(const struct b *p);",
        "struct a; struct b; void f(const struct a *p); void g(const struct b *p);",
    ],
)
def test_the_order_of_functions_does_not_matter(c, tmp_path):
    opaque = "struct a; " in c
    head = struct("T", "priv opaque: u8" if opaque else "x: i32")
    takes = "std.ffi.Ptr<T>" if opaque else "T"
    functions = [f"fn f(p: {takes})", f"fn g(p: {takes})"]
    first, second = (
        {k: v[0] for k, v in judge(tmp_path, c, head + one("\n".join(order))).items()}
        for order in (functions, functions[::-1])
    )
    assert first == second and first["S.g"] != "correct", (first, second)


BITS = "struct s { unsigned a : 3; int b : 9; unsigned char c; };"


def test_bit_fields_need_the_generated_accessors(tmp_path):
    good, _ = generated(BITS, tmp_path)
    assert judge(tmp_path, BITS, good)["s"][0] == "correct"
    for right, wrong in [("s.bits0_, 0, 3", "s.bits0_, 1, 3"), ("55).to_i64() >> 55", "54).to_i64() >> 54")]:
        assert right in good
        assert judge(tmp_path, BITS, good.replace(right, wrong))["s"][0] == "unchecked"


def test_bit_fields_by_value(tmp_path):
    c = "struct s { int a : 3; };"
    good, _ = generated(c, tmp_path)
    assert judge(tmp_path, c + " void f(struct s x);", good + one("fn f(move x: s)"))["S.f"][0] == "unchecked"


def test_a_shared_placeholder_does_not_depend_on_the_order(tmp_path):
    c = "struct win; struct tex; struct img { struct win *w; }; void f(const struct img *i); void g(struct tex *t);"
    head = struct("Obj", "priv opaque: u8") + struct("Img", "w: std.ffi.MutPtr<Obj>")
    functions = ["fn f(i: Img)", "fn g(t: std.ffi.MutPtr<Obj>)"]
    reports = [judge(tmp_path, c, head + one("\n".join(x))) for x in (functions, functions[::-1])]
    first, second = ({name: kind for name, (kind, _) in r.items()} for r in reports)
    assert first == second and first["S.f"] == "unchecked", reports


def test_one_bad_struct_in_a_web_of_pointers(tmp_path):
    n = 30
    c = "struct z0 { int a; };" + "".join(f"struct z{i} {{ struct z{i - 1} *p, *q; }};" for i in range(1, n))
    blood = struct("z0", "a: f32") + "".join(
        struct(f"z{i}", f"p: std.ffi.MutPtr<z{i - 1}>, q: std.ffi.MutPtr<z{i - 1}>") for i in range(1, n)
    )
    assert judge(tmp_path, c, blood)["z0"][0] == "incorrect"


def test_a_very_long_chain_of_structs(tmp_path):
    n = 400
    c = "struct z0 { int a; };" + "".join(f"struct z{i} {{ struct z{i - 1} *p; }};" for i in range(1, n))
    blood = struct("z0", "a: i32") + "".join(struct(f"z{i}", f"p: std.ffi.MutPtr<z{i - 1}>") for i in range(1, n))
    assert judge(tmp_path, f"{c} void f(struct z{n - 1} *x);", blood + one(f"fn f(mut x: z{n - 1})"))


def test_structs_that_point_to_each_other(tmp_path):
    names = [f"n{i}" for i in range(9)]
    c = "".join(f"struct {n};" for n in names)
    c += "".join(f"struct {n} {{ " + "".join(f"struct {m} *{m}; " for m in names) + "};" for n in names)
    blood = "".join(struct(n, ", ".join(f"{m}: std.ffi.MutPtr<{m}>" for m in names)) for n in names)
    assert {kind for kind, _ in judge(tmp_path, c, blood).values()} == {"correct"}


def test_bit_field_structs_that_swap_places(tmp_path):
    c = BITS + " struct o { struct s p; struct s q; };"
    good, _ = generated(c, tmp_path)
    swapped = good.replace("p: s\n", "P\n").replace("q: s\n", "p: s\n").replace("P\n", "q: s\n")
    assert swapped != good
    assert judge(tmp_path, c, good)["o"][0] == "correct"
    assert judge(tmp_path, c, swapped)["o"][0] == "incorrect"
    broken = good + "\nfn bindgen_get32(words: [u32], at: u64, width: u64) -> u64 { 0 }\n"
    assert judge(tmp_path, c, broken)["s"][0] == "unchecked"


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
        "correct": {"S.keep", "S.keep_mine", "S.salt"},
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
            "S.text",
        },
    }


def test_a_va_list_is_not_compared(tmp_path):
    (tmp_path / "v.h").write_text("#include <stdarg.h>\nint f(va_list args);\n")
    bindings = (
        "@repr(C) @derive(Copy)\nstruct List { at: u64 }\n"
        'extern service V {\n    fn f(mut args: Option<List>) -> i32 = "f"\n}\n'
    )
    code, out = check(tmp_path, bindings, tmp_path / "v.h")
    assert (code, out["unchecked"][0]["why"]) == (0, "args: va_list"), out


@pytest.mark.parametrize("byte", ["i8", "u8"])
def test_an_array_of_plain_char_takes_either_sign(byte, tmp_path):
    (tmp_path / "c.h").write_text("struct label { char name[4]; };\nint f(const struct label *l);\n")
    bindings = (
        f"@repr(C) @derive(Copy)\nstruct label {{ name: [{byte}; 4] }}\n"
        'extern service C {\n    fn f(l: label) -> i32 = "f"\n}\n'
    )
    code, out = check(tmp_path, bindings, tmp_path / "c.h")
    assert (code, out["incorrect"], out["unchecked"]) == (0, [], []), out


@pytest.mark.parametrize(
    "header, bindings, why",
    [
        (
            "int f(void);\n",
            'extern service C {\n    fn f() -> i32 fails { std.os.Errno } = "f"\n}\n',
            "fails: the header does not say that a negative result sets errno",
        ),
        (
            "typedef struct { int w; } Rect;\nint f(const Rect *r);\n",
            "@repr(C) @derive(Copy)\nstruct Rect { w: i32 }\n"
            'extern service C {\n    fn f(r: gui.Rect) -> i32 = "f"\n}\n',
            "r: gui.Rect is not declared in the files given",
        ),
    ],
    ids=["fails", "namespace"],
)
def test_what_the_header_cannot_say_is_unchecked(tmp_path, header, bindings, why):
    (tmp_path / "h.h").write_text(header)
    code, out = check(tmp_path, bindings, tmp_path / "h.h")
    assert code == 0 and [e["why"] for e in out["unchecked"] if "function" in e] == [why], out


def test_bit_fields_of_a_struct_with_a_keyword_name(tmp_path):
    generated("struct match { int low : 3; };\nint f(struct match *m);\n", tmp_path)
    code, out, _ = cli("check", "case.h", "out/src/bindings.blood", cwd=tmp_path)
    assert (code, names(out["correct"]), out["unchecked"]) == (0, ["C.f", "match"], []), out


def test_a_folder_stands_for_its_files(tmp_path):
    (tmp_path / "x.h").write_text("struct s { int a; };\nint f(struct s *p);\nint g(int a);\n")
    (tmp_path / "src/deep").mkdir(parents=True)
    (tmp_path / "src/types.blood").write_text("namespace x\n\n@repr(C)\npub struct s { a: i64 }\n")
    (tmp_path / "src/deep/calls.blood").write_text(
        "namespace x\n// a comment\nextern service L {\n"
        "    fn f(mut p: s) -> i32\n    @unsafe\n    fn g(a: i32) -> i32\n}\n"
    )
    (tmp_path / "src/notes.txt").write_text("not Blood")
    code, out, _ = cli("check", "x.h", "src", "src/types.blood", cwd=tmp_path)
    where = {names([e])[0]: (kind, e["file"], e["line"]) for kind in ("correct", "incorrect") for e in out[kind]}
    calls = "src/deep/calls.blood"
    assert (code, out["unchecked"]) == (1, [])
    assert where == {
        "L.f": ("incorrect", calls, 4),
        "L.g": ("correct", calls, 6),
        "s": ("incorrect", "src/types.blood", 4),
    }


def test_a_folder_without_blood_files(tmp_path):
    (tmp_path / "x.h").write_text("int f(void);\n")
    (tmp_path / "src").mkdir()
    code, out, _ = cli("check", "x.h", "src", cwd=tmp_path)
    assert (code, out["error"], out["details"]) == (2, "no Blood files in the folder", ["src"])


def test_the_file_that_cannot_be_read_is_named(tmp_path):
    (tmp_path / "x.h").write_text("int f(void);\n")
    (tmp_path / "a.blood").write_text("extern service L {\n    fn f() -> i32\n}\n")
    (tmp_path / "b.blood").write_text("namespace b\nextern service {\n}\n")
    code, out, _ = cli("check", "x.h", "a.blood", "b.blood", cwd=tmp_path)
    assert (code, out["error"]) == (2, "could not read the Blood file")
    assert out["details"][0].startswith("b.blood:2: "), out


CONSTANTS = """#include <stdio.h>
#define LIMIT 5
#define MASK 0xFFFFFFFFu
#define RATIO 1.5f
#define PI 3.25
#define NAME "a // b"
#define WHERE __LINE__
#define TWICE(x) (2 * (x))
#define EMPTY
#define SUM (LIMIT + 1)
enum { FIRST = -1, SECOND, BIG = 1 << 20 };
struct s { enum { INSIDE = 7 } kind; };
int f(void);
"""


@pytest.mark.parametrize(
    "blood, kind",
    [
        ("LIMIT: i32 = 5", "correct"),
        ("LIMIT: i32 = 6", "incorrect"),
        ("LIMIT = 5", "correct"),
        ("LIMIT: u8 = 0x5u8  // five", "correct"),
        ("LIMIT: i32 = 0b101", "correct"),
        ("LIMIT: i32 = 2 + 3", "unchecked"),
        ("LIMIT: i32 = OTHER", "unchecked"),
        ("MASK: i32 = -1", "correct"),
        ("MASK: i64 = -1", "incorrect"),
        ("MASK: u32 = 4_294_967_295", "correct"),
        ("RATIO: f32 = 1.5", "correct"),
        ("RATIO: f32 = 1.25", "incorrect"),
        ("PI: f64 = 3.25", "correct"),
        ("PI: f64 = 32.5e-1", "correct"),
        ("PI: f64 = 3.2500001", "unchecked"),
        ("PI: f64 = 3.2501", "incorrect"),
        ('NAME: str = "a // b"  // it', "correct"),
        (r'NAME: str = "a \x2f\u{2f} b"', "correct"),
        ('NAME: str = "a"', "incorrect"),
        ('NAME: str = "a ${LIMIT}"', "unchecked"),
        ("PI: f64 = std.f64.from_bits(0x400a000000000000u64)", "correct"),
        ("SUM: i32 = 6", "correct"),
        ("FIRST: i32 = -1", "correct"),
        ("SECOND: i32 = 1", "incorrect"),
        ("BIG: i32 = 1048576", "correct"),
        ("INSIDE: u32 = 8", "incorrect"),
        ("WHERE: i32 = 7", "unchecked"),
        ("BUFSIZ: i32 = 3", "unchecked"),  # from stdio.h
        ('PAIRS: [(str, i32); 1] = [("a", 1)]', None),
        ("TWICE: i32 = 2", None),
        ("EMPTY: i32 = 2", None),
        ("OTHER: i32 = 2", None),
    ],
)
def test_constants(blood, kind, tmp_path):
    (tmp_path / "x.h").write_text(CONSTANTS)
    text = f"namespace x\n{one('fn f() -> i32')}\npub const {blood}\nfn g() {{\n    const LIMIT = 9\n}}\n"
    (tmp_path / "x.blood").write_text(text)
    code, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    found = [(k, e["line"]) for k in ("correct", "incorrect", "unchecked") for e in out[k] if "constant" in e]
    assert found == ([(kind, 6)] if kind else []), out
    assert code == (kind == "incorrect")


SHIM = """#include <cstdint>
#include <string>
#include <vector>
namespace app {
struct Point { float x, y; };
struct Owner { ~Owner(); int a; };
int helper(int a) { return a; }
}
extern "C" {
int32_t shim_sum(const float *v, int32_t n) { std::vector<float> all(v, v + n); return app::helper(n); }
bool shim_move(app::Point *p, double by);
}
namespace app { extern "C" void shim_name(const std::string &s); }
extern "C" void shim_own(app::Owner o);
int not_c(int a);
"""


@pytest.mark.parametrize(
    "blood, kind",
    [
        ("fn shim_sum(v: std.ffi.Ptr<f32>, n: i32) -> i32", "correct"),
        ("fn shim_sum(v: std.ffi.Ptr<f32>, n: i64) -> i32", "incorrect"),
        ("fn shim_sum(v: std.ffi.Ptr<f32>) -> i32", "incorrect"),
        ("fn shim_move(mut p: Point, by: f64) -> bool", "correct"),
        ("fn shim_move(mut p: Point, by: f32) -> bool", "incorrect"),
        ("fn shim_name(s: std.ffi.CStr)", "unchecked"),
        ("fn shim_own(o: std.ffi.MutPtr<()>)", "unchecked"),
        ("fn not_c(a: i32) -> i32", "unchecked"),
    ],
)
def test_functions_of_a_cpp_file(blood, kind, tmp_path):
    (tmp_path / "shim.cpp").write_text(SHIM)
    (tmp_path / "x.blood").write_text(f"{struct('Point', 'x: f32, y: f32')}\n{one(blood)}")
    _, out, r = cli("check", "shim.cpp", "x.blood", cwd=tmp_path)
    assert "error" not in out, out
    [found] = [k for k in ("correct", "incorrect", "unchecked") for e in out[k] if "function" in e]
    assert found == kind, out


@pytest.mark.parametrize("suffix", ["cpp", "mm"])
def test_enumerators_of_a_cpp_file(suffix, tmp_path):
    (tmp_path / "included.h").write_text("enum { INCLUDED = 5 };\n")
    (tmp_path / f"x.{suffix}").write_text(
        '#include "included.h"\n'
        "enum { LIMIT = 5, NEGATIVE = -7, EXPRESSION = LIMIT + 2, SHADOWED = 5 };\n"
        "#define SHADOWED 9\n"
        "enum Wide : unsigned long long { HUGE = 0xFFFFFFFFFFFFFFFFULL };\n"
        "enum class Scoped { SCOPED = 5 };\n"
        "struct Owner { enum { MEMBER = 5 }; };\n"
        "namespace other { enum { NAMESPACED = 5 }; }\n"
        'extern "C" { enum { LINKED = 5 }; }\n'
        'namespace other { extern "C" { enum { NS_LINKED = 5 }; } }\n'
        "#define MACRO 5\n"
        'extern "C" int g(int a);\n'
    )
    (tmp_path / "x.blood").write_text(
        "const LIMIT: i32 = 6\nconst NEGATIVE: i32 = -7\n"
        "const EXPRESSION: i32 = 3 + 4\nconst HUGE: u64 = 18446744073709551615\n"
        "const SCOPED: i32 = 6\nconst MEMBER: i32 = 6\n"
        "const NAMESPACED: i32 = 6\nconst MACRO: i32 = 6\n"
        "const LINKED: i32 = 6\nconst NS_LINKED: i32 = 6\n"
        "const SHADOWED: i32 = 9\nconst INCLUDED: i32 = 6\n" + one("fn g(a: i32) -> i32")
    )
    code, out, _ = cli("check", f"x.{suffix}", "x.blood", cwd=tmp_path)
    assert code == 1, out
    assert [e["constant"] for e in out["incorrect"]] == ["LIMIT", "LINKED"], out
    assert out["incorrect"][0]["differences"] == ["Blood has 6, C has 5"], out
    assert [e["constant"] for e in out["correct"] if "constant" in e] == ["NEGATIVE", "HUGE"], out
    assert [e["constant"] for e in out["unchecked"]] == ["EXPRESSION"], out
    assert any(e.get("function") == "S.g" for e in out["correct"]), out


def test_enumerators_of_an_objective_c_file(tmp_path):
    (tmp_path / "x.m").write_text("enum { LIMIT = 5, MATCH = 7 };\nint g(int a);\n")
    (tmp_path / "x.blood").write_text("const LIMIT: i32 = 6\nconst MATCH: i32 = 7\n" + one("fn g(a: i32) -> i32"))
    code, out, _ = cli("check", "x.m", "x.blood", cwd=tmp_path)
    assert code == 1, out
    assert [e["constant"] for e in out["incorrect"]] == ["LIMIT"], out
    assert [e["constant"] for e in out["correct"] if "constant" in e] == ["MATCH"], out


def test_a_c_file_defines_what_it_declares(tmp_path):
    (tmp_path / "x.c").write_text("int f(int a) { return a; }\nstatic int g(int a) { return a; }\nint h(int);\n")
    out = judge_file(tmp_path, "x.c", "fn f(a: i32) -> i32\n fn g(a: i32) -> i32\n fn h(a: i32) -> i32")
    assert (names(out["correct"]), names(out["incorrect"])) == (["S.f", "S.h"], ["S.g"]), out


def test_an_objective_c_file(tmp_path):
    (tmp_path / "x.mm").write_text('extern "C" int f(int a) { return a; }\n@interface A\n- (int)f:(long)a;\n@end\n')
    out = judge_file(tmp_path, "x.mm", "fn f(a: i64) -> i32")
    assert names(out["incorrect"]) == ["S.f"], out


def judge_file(tmp_path, name, blood):
    (tmp_path / "x.blood").write_text(one(blood))
    return cli("check", name, "x.blood", cwd=tmp_path)[1]


def test_generate_does_not_read_cpp(tmp_path):
    (tmp_path / "x.hpp").write_text("int f(int a);\n")
    code, out, _ = cli("generate", "x.hpp", "--name", "x", "-o", "out", cwd=tmp_path)
    assert (code, out["error"]) == (2, "not a C header")


def test_only_constants_at_the_top_and_for_this_system(tmp_path):
    (tmp_path / "x.h").write_text("#define A 1\n#define B 1\n#define C 1\n#define D 1\n#define E 1\n")
    (tmp_path / "x.blood").write_text(
        """@target(os: "macos")
pub const A: i32 = 2
@target(os: "linux")
pub const B: i32 = 2
fn f() -> i32 { const C = 2
    C }
const PAIR: (i32, i32) = (1, 2)
const D: i32 = 2
fn broken( {
const E: i32 = 2
"""
    )
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    assert [e["constant"] for e in out["incorrect"]] == ["B", "D"], out


def test_the_macros_of_a_source_file_are_its_own(tmp_path):
    (tmp_path / "x.h").write_text("#define SIDE 2\n")
    (tmp_path / "x.c").write_text('#include "x.h"\n#define ROOM 64\nint f(void) { return ROOM; }\n')
    (tmp_path / "x.blood").write_text(one("fn f() -> i32") + "const ROOM: i32 = 128\nconst SIDE: i32 = 3\n")
    code, out, _ = cli("check", "x.c", "x.blood", cwd=tmp_path)
    assert (code, [e["constant"] for e in out["unchecked"]]) == (0, ["ROOM", "SIDE"]), out


def test_unknown_symbol_suggests_close_match(tmp_path):
    (tmp_path / "x.h").write_text("int window_open(int a);\n")
    (tmp_path / "x.blood").write_text('extern service L { fn open(a: i32) -> i32 = "windw_open" }\n')
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    reasons = [e["why"] for e in out["unchecked"]]
    assert any("windw_open" in r and "did you mean window_open?" in r for r in reasons), out
