"""Structs and bit-fields: documentation, big structs, and accessors that `verify` must reject."""

import pytest
from test_cli import cli, edit, generated, needs_blood

ANONYMOUS = """
struct outer {
    struct {
        int inner; /**< of inner */
    } in;
    struct {
        int joined; /**< of joined */
    };
    union {
        int either; /**< of either */
        float other;
    };
    struct {
        unsigned bit : 3; /**< of bit */
    } each[2];
};
typedef struct {
    union {
        unsigned in; /**< of in */
    };
    union {
        unsigned out; /**< of out */
    };
} twins;
int f(struct outer *a, twins *b);
"""

MEMBERS = """
struct __attribute__((packed)) s { char tag; unsigned long long wide; _Bool on; };
struct flag { _Bool only : 1; };
int f(struct s *a, struct flag *b);
"""


def generate(tmp_path, header):
    generated(header, tmp_path)
    return tmp_path / "out/src/bindings.blood"


def test_fields_of_nameless_records_keep_their_documentation(tmp_path):
    text = generate(tmp_path, ANONYMOUS).read_text()
    for name, declaration in [
        ("inner", "pub inner: i32"),
        ("joined", "pub joined: i32"),
        ("either", "pub either: i32"),
        ("in", "pub in: u32"),
        ("out", "pub out: u32"),
    ]:
        assert f"/// of {name}\n    {declaration}" in text
    assert "/// of bit\npub fn outer_each.bit(" in text


@needs_blood
@pytest.mark.parametrize("member", ["int a{};", "int a{}:7;"])
def test_verify_takes_a_struct_with_hundreds_of_members(tmp_path, member):
    members = "".join(member.format(i) for i in range(600))
    generate(tmp_path, f"struct s {{ {members} }};\nint f(struct s *x);\n")
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out


@needs_blood
@pytest.mark.parametrize(
    "right, wrong",
    [
        # The second and third bytes of a wide member are folded together.
        (
            "s.bits1_, 0, 64) }",
            "s.bits1_, 0, 64) ^ ((bindgen_get8(s.bits1_, 8, 8) ^ bindgen_get8(s.bits1_, 16, 8)) * 0x10100) }",
        ),
        # A getter that can only say true.
        ("bindgen_get8(s.bits0_, 0, 1) != 0", "true"),
    ],
)
def test_verify_rejects_a_wrong_accessor(tmp_path, right, wrong):
    source = generate(tmp_path, MEMBERS)
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    edit(source, right, wrong, 1)
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, "struct layouts differ from C"), out


@pytest.mark.parametrize("kind", ["struct", "union"])
def test_a_record_that_a_typedef_aligns_more_stays_opaque(tmp_path, kind):
    """Blood would align its own copy to 4, and C, which may rely on 16, then crashes."""
    header = f"""
    typedef {kind} {{ float m[5]; }} wide __attribute__((aligned(16)));
    wide make(void);
    void reset(wide *v);
    """
    _, skipped = generated(header, tmp_path)
    assert skipped["wide"] == f"packed or aligned {kind}"
    assert skipped["make"] == "by-value field of unsupported type wide"
    assert "std.ffi.MutPtr<wide>" in (tmp_path / "out/src/bindings.blood").read_text()
