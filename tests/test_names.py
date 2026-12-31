"""Names that C keeps apart must stay apart in Blood, and in the C that we write."""

import random
import re
import subprocess

import pytest
from test_cli import cli, generated, needs_blood


def generate(tmp_path, header, *flags):
    return generated(header, tmp_path, *flags)[0]


def test_a_tag_is_not_the_typedef_of_another_struct(tmp_path):
    text = generate(
        tmp_path,
        """struct Foo { int a; };
        struct Bar { double x; };
        typedef struct Bar Foo;
        struct Gone;
        typedef struct { int a; } Gone;
        void f(struct Foo *a, Foo *b, struct Gone *c, Gone *d);""",
    )
    assert "pub struct Foo {\n    pub x: f64\n}" in text
    assert "pub struct Foo_ {\n    pub a: i32\n}" in text
    assert "a: Option<Foo_>, mut b: Option<Foo>, c: Option<std.ffi.MutPtr<Gone_>>, mut d: Option<Gone>" in text


def test_names_that_are_free_stay(tmp_path):
    text = generate(
        tmp_path,
        """struct Z;
        void f(struct Y *y);
        void g(struct Y *y, struct Z *z);
        typedef struct { int call_0; unsigned on : 1; } main_loop;
        void h(main_loop *m, int arg0, int);""",
    )
    for name in ("struct Y {", "struct Z {", "struct main_loop {", "pub call_0:", "main_loop.set_on(", "arg2_: i32"):
        assert name in text
    assert "Y_" not in text


@pytest.mark.parametrize("name", ["g", "bindgen_0"])
def test_a_wrapper_parameter_hides_nothing(name, tmp_path):
    """`g = g;` compiles, and `verify` cannot see that it writes nothing."""
    header = "extern int g;\n#define bindgen_0 g\n" if name == "g" else "extern int bindgen_0;\n"
    generate(tmp_path, header, "--wrap")
    wrappers = (tmp_path / "out/native/wrappers.c").read_text()
    assert f"{{ {name} = bindgen_0_; }}" in wrappers


# Names that are used by C here and by Blood or blood-bindgen there.
POOL = """a b x set_a set_x bits0_ anon0 arg0_ anon0_ Option Option_ C C_ Self self _ zero main BindgenProbe
bindgen_get32 bindgen_call_0 call_0 std std_ i32 str str_ Address Vec s v p o out round bindgen_0 bindgen_make_a
let fn move view Self_ self_""".split()


def random_header(seed: int) -> str:
    """Declarations that draw from one pool for every namespace of C, and macros that come after them."""
    r = random.Random(seed)
    ordinary, tags, records, lines = set(), set(), [], []

    def fresh(used):
        name = r.choice([n for n in POOL if n not in used])
        used.add(name)
        return name

    def members(depth=0):
        used, out = set(), []
        for _ in range(r.randint(1, 4)):
            kind = r.choice(["int", "double", "bits", "bits", "inner"] if depth < 1 else ["int", "bits"])
            if kind == "bits":
                out.append(f"unsigned {fresh(used)} : {r.randint(1, 9)};")
            elif kind == "inner":
                out.append(
                    f"{r.choice(['struct', 'union'])} {{ int {fresh(used)}; float {fresh(used)}; }} {fresh(used)};"
                )
            else:
                out.append(f"{kind} {fresh(used)};")
        return " ".join(out)

    for _ in range(r.randint(3, 8)):
        shape = r.choice(["tag", "tag", "typedef", "alias", "opaque"])
        if shape == "typedef":
            name = fresh(ordinary)
            lines.append(f"typedef struct {{ {members()} }} {name};")
            records.append(name)
            continue
        tag = fresh(tags)
        lines.append(f"struct {tag}" + ("" if shape == "opaque" else f" {{ {members()} }}") + ";")
        if shape == "alias":
            name = fresh(ordinary)
            lines.append(f"typedef struct {tag} {name};")
            records.append(name)
        else:
            records.append(f"struct {tag}")
    for _ in range(r.randint(1, 3)):
        lines.append(f"enum {{ {fresh(ordinary)} = {r.randint(0, 99)} }};")
    for _ in range(r.randint(2, 6)):
        used = set()
        params = [f"{t} *{r.choice(['', fresh(used)])}" for t in r.choices(records, k=r.randint(0, 3))]
        params += [f"int {r.choice(['', fresh(used)])}" for _ in range(r.randint(0, 3))]
        if r.random() < 0.2:
            params.append(f"struct {r.choice(POOL)} *")
        lines.append(f"void {fresh(ordinary)}({', '.join(params) or 'void'});")
    for _ in range(r.randint(0, 2)):
        lines.append(f"extern int {fresh(ordinary)};")
        lines.append(f"static inline int {fresh(ordinary)}(int {r.choice(POOL)}) {{ return 1; }}")
    for name in r.sample(POOL, r.randint(0, 8)):
        lines.append(f"#define {name} {r.randint(0, 99)}")
    return "\n".join(lines) + "\n"


def is_c(header: str, tmp_path) -> bool:
    (tmp_path / "h.h").write_text(header)
    source = '#include "h.h"\nint main(void) { return 0; }\n'
    command = ["clang", "-w", "-fsyntax-only", "-x", "c", "-"]
    return not subprocess.run(command, input=source, text=True, cwd=tmp_path, capture_output=True).returncode


def check_random(seed: int, tmp_path) -> bool:
    header = random_header(seed)
    if not is_c(header, tmp_path):
        return False
    text = generate(tmp_path, header, "--wrap")
    types = re.findall(r"^pub (?:struct|const) ([\w#]+)", text, re.M)
    assert len(types) == len(set(types)), header
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, f"{out}\n{header}"
    return True


def test_a_renamed_type_keeps_its_docs(tmp_path):
    text = generate(tmp_path, "/** A choice. */\ntypedef struct { int a; } Option;\nint f(Option *o);")
    assert "/// A choice.\n@repr(C) @derive(Copy)\npub struct Option_ {" in text


def test_an_unread_tag_does_not_document_the_typedef_of_another(tmp_path):
    header = """/** The tag. */
        struct Foo { int x; };
        /** The typedef. */
        typedef struct Bar { double x; } Foo;
        void use(Foo *f);"""
    text = generate(tmp_path, header, "--allow", "use")
    assert "The typedef." in text
    assert "The tag." not in text


TAG = "struct Foo { double z; };\n"
TYPEDEF = "typedef struct Bar { int a; } Foo;\n"


@pytest.mark.parametrize("header", [TAG + TYPEDEF, TYPEDEF + TAG], ids=["tag first", "typedef first"])
def test_check_does_not_guess_between_a_tag_and_a_typedef(header, tmp_path):
    (tmp_path / "h.h").write_text(header)
    (tmp_path / "b.blood").write_text("@repr(C)\nstruct Foo_ { a: i32 }\n")
    code, out, _ = cli("check", "h.h", "b.blood", cwd=tmp_path)
    assert (code, out["correct"], [e["struct"] for e in out["unchecked"]]) == (0, [], ["Foo_"]), out
    code, out, _ = cli("check", "h.h", "b.blood", "--struct", "Foo_=struct Foo", cwd=tmp_path)
    assert (code, [e["struct"] for e in out["incorrect"]]) == (1, ["Foo_"]), out


def test_check_takes_a_tag_and_its_typedef_for_one_struct(tmp_path):
    (tmp_path / "h.h").write_text("typedef struct _Foo { int a; } Foo;\n")
    (tmp_path / "b.blood").write_text("@repr(C)\nstruct RawFoo { a: i32 }\n")
    code, out, _ = cli("check", "h.h", "b.blood", cwd=tmp_path)
    assert (code, [e["struct"] for e in out["correct"]]) == (0, ["RawFoo"]), out


def test_a_tag_yields_to_any_typedef_of_another_struct(tmp_path):
    header = "struct A { int a; };\ntypedef struct A B;\ntypedef struct A Foo;\nstruct Foo { double z; };\n"
    assert "pub struct Foo_ {\n    pub z: f64" in generate(tmp_path, header)


@needs_blood
@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5, 6])
def test_random_headers(seed, tmp_path):
    # Not every draw is valid C: take the first one of the seed that is.
    assert any(check_random(seed * 1000 + i, tmp_path) for i in range(50))


@needs_blood
def test_verify_pairs_structs_as_generate_named_them(tmp_path):
    """A similar name is no evidence about our own bindings, and a tag of a parameter list is not a typedef."""
    generate(
        tmp_path,
        """struct self { int a; }; typedef struct self i32; struct Option { int b; }; typedef struct Option Self;
        void f(i32 *x, struct Self *y); void g(struct p *x); void h(struct p *x, struct i32 *y);""",
    )
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out


def test_a_function_does_not_hide_a_struct_of_its_name(tmp_path):
    text = generate(tmp_path, "int timer(void);\nstruct timer { int a; };\n")
    assert "pub struct timer {" in text and "fn timer()" in text


@needs_blood
def test_verify_takes_a_member_that_c_calls_anon0(tmp_path):
    header = "typedef struct { union { char type; } anon0; _Bool other; char d; } pair;\nstruct outer { pair d; };\n"
    generate(tmp_path, header + "int f(struct outer *o);\n")
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
