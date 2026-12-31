"""All naming in Blood is here, so nothing collides: a free C name stays, and the others get `_`."""

import re

# Names that a C struct or constant cannot have in the bindings. It gets a trailing underscore.
TAKEN = frozenset(
    """Address C Option String Substring Vec bool buf dyn f16 f32 f64 i8 i16 i32 i64 i128 simd std str u8 u16 u32 u64
    u128 all assert fail fork provide quote race race_ok scope try with_timeout""".split()
)

# The programs that Blood builds define these themselves, so a binding would not reach C.
RUNTIME = frozenset({"_Block_copy", "_Block_release"})

# Declared by calls.blood, layout_tests.blood (its locals too) and the bit-field helpers.
GENERATED = re.compile(r"main|BindgenProbe|bindgen_(s|t|round|(get|set|call)_?\d+)")


def unwritable(name: str) -> str | None:
    """Why Blood cannot write a name of C."""
    if not re.fullmatch(r"\w*", name, re.ASCII):
        return "name that is not ASCII"
    return "name over 128 bytes" if len(name) > 128 else None


def unique(wanted: list[str], used: set[str], avoid=frozenset()) -> list[str]:
    """A name for each of `wanted`, added to `used`: free ones keep theirs, and made up ones also miss `avoid`."""
    names = [None if n in used or used.add(n) else n for n in wanted]  # `add` returns None
    for i, name in enumerate(wanted):
        if names[i] is None:
            while name in used or name in avoid:
                name += "_"
            used.add(name)
            names[i] = name
    return names


def reserved(c_names) -> set[str]:
    """What neither a type nor a constant may be called. Blood declares `r#self` as both, and cannot use it."""
    return set(TAKEN) | {"self"} | {n for n in c_names if GENERATED.fullmatch(n)}


def parameters(spellings: list[str]) -> list[str]:
    """`C` would hide the service of the same name."""
    used = set(spellings)
    bad = ("", "_", "C")
    return [unique([f"arg{i}_"], used)[0] if n in bad or unwritable(n) else n for i, n in enumerate(spellings)]


def probe_prefix(c_names) -> str:
    """The start of the symbols and locals of probe.c, which no name of the header starts with."""
    prefix = "bindgen"
    while any(re.fullmatch(prefix + r"_((make|check|callback)_\w+|s|p|v|o|out|round)", n) for n in c_names):
        prefix += "_"
    return prefix
