"""`verify`: the generated package against what C does, and against a second reading of the header."""

import itertools
import json
import pathlib
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from . import abi, blood, check, layout, probes, target, wrap
from .model import Failure, Library, Record

REGENERATE = (
    "run generate again with the header, -I and -D that the library was built with; do not edit "
    "bindings.blood; if it persists, report a blood-bindgen bug"
)


def needs(lib: Library, f) -> tuple:
    """What `abi.same` must know about one function."""
    if target.arm():  # there, Blood and clang spell every struct the same
        return (0, 0), [(0, 0)] * len(f.params)
    result = layout.eightbytes(lib.structs, f.result) if isinstance(f.result, Record) else (0, 0)
    return result, [layout.eightbytes(lib.structs, p.type) if p.how == "move" else (0, 0) for p in f.params]


ABI = "bindgen_abi_"


def verify(folder: pathlib.Path, name: str, reader, libs: list[str], lib: Library) -> dict:
    """Check the bindings in `folder` against C. Works in a temporary folder and needs no compiled library."""
    header, cflags = reader.header, reader.cflags
    source = folder / "src/bindings.blood"
    if not source.is_file():
        raise Failure("bindings not found", "pass the folder that `generate -o` wrote", [str(source)])
    try:
        text, head = source.read_text(encoding="utf-8"), blood.heading(name, header)
    except UnicodeDecodeError as e:
        raise Failure("the package is not what generate writes", REGENERATE, [f"{source}: {e}"], code=1) from e
    doubt = blood.version_doubt()
    if doubt:
        print(f"blood-bindgen: {doubt}", file=sys.stderr)
    try:
        compare(text, head, name, header, cflags, lib)
    except Failure as e:
        if doubt:
            e.details.insert(0, f"{doubt}: the version may be the cause")
        raise
    # C cannot tell if the symbol, the mode or the name is the right one, so nothing may differ.
    if wrong := edits(folder, blood.package(name, header, cflags, libs, lib)[0]):
        raise Failure("the package is not what generate writes", REGENERATE, wrong, code=1)
    done = {"ok": True, "structs_checked": len(lib.structs), "functions_checked": len(lib.functions)}
    # Last, because it may read more types into `lib`.
    if wrong := check.contradictions(reader, lib, text):
        raise Failure("the declarations differ from the header", REGENERATE, wrong[:10], code=1)
    return done


def compare(text: str, head: str, name: str, header: str, cflags: list[str], lib: Library):
    with tempfile.TemporaryDirectory(prefix="blood-bindgen-") as tmp:
        layouts, signatures = pathlib.Path(tmp, "layouts"), pathlib.Path(tmp, "signatures")
        types = {"src/bindings.blood": text.split("\npub extern service C {")[0] + "\n"}
        checks = []  # (error, arguments of `run`)
        if lib.structs:
            # Blood compiles C without our -I and -D, so it gets the preprocessed probe.
            blood.write(
                layouts,
                {
                    "package.blood": blood.manifest(
                        name, [f"{lib.probe}_make_*", f"{lib.probe}_check_*"], 'c_sources: ["native/probe.c"]'
                    ),
                    **types,
                    "src/layout_tests.blood": blood.layout_tests(head, lib),
                    "native/probe.c": probes.preprocess(probes.makers(header, lib), cflags),
                },
            )
            checks.append(("struct layouts differ from C", (layouts, "test", "--json")))
        if not all(map(blood.omission, lib.constants)):
            values = pathlib.Path(tmp, "constants")
            blood.write(
                values,
                {
                    "package.blood": blood.manifest(name, [], "libs: []"),
                    **types,
                    "src/constant_tests.blood": blood.constant_tests(head, lib),
                },
            )
            checks.append(("constants differ from C", (values, "test", "--json")))
        blood.write(
            signatures,
            {
                "package.blood": blood.manifest(name, [ABI + f.symbol for f in lib.functions], "libs: []"),
                # Under its own name, a symbol like `free` would mix with the runtime's declaration of it.
                "src/bindings.blood": re.sub(r'(?m)^( *fn .*= )"', rf'\1"{ABI}', text),
                "src/calls.blood": blood.calls(head, lib),
            },
        )
        build = ("build", f"{name}.main", "--emit", "ir", "-o", f"{tmp}/ir", "--json")
        arguments = build if lib.functions else ("check", "--format=json")
        checks.append(("Blood rejects the bindings", (signatures, *arguments)))
        with ThreadPoolExecutor() as pool:
            for (error, arguments), out in zip(checks, pool.map(lambda c: blood.run(*c[1]), checks), strict=True):
                # Without optimization clang may keep an unused `static inline` of the header, and ask for its library.
                if not out["ok"] and re.search("undefined (symbol|reference)", json.dumps(out), re.I):
                    out = blood.run(*arguments, "--release")
                if not out["ok"]:
                    ran = out.get("choices") or error[:6] != "struct"  # else no layout test did
                    raise Failure(error if ran else "Blood rejects the bindings", REGENERATE, blood.problems(out), 1)
        wrong = []
        if lib.functions:
            ir = "\n".join(p.read_text() for p in sorted(pathlib.Path(tmp, "ir").glob("*.ll")))
            # Only the declarations of the renamed symbols, with the prefix taken off again.
            found = re.findall(rf'^(declare .*@"?){ABI}(.*)$', ir, re.M)
            ours = "\n".join(before + after for before, after in found)
            symbols = [f.symbol for f in lib.functions]
            # Blood calls a wrapper, so C declares the wrapper: its types are those of the header.
            names = [f.symbol if f.body else f.name for f in lib.functions]
            prototypes = "".join(f"{f.prototype};\n" for f in lib.functions if f.body)
            theirs = probes.declarations_ir(header, cflags, names, prototypes)
            wrong = abi.differences(symbols, ours, theirs, {f.symbol: needs(lib, f) for f in lib.functions})
        if wrong:
            raise Failure("function signatures differ from C", REGENERATE, wrong[:10], code=1)


def edits(folder: pathlib.Path, files: dict[str, str]) -> list[str]:
    """For each file that is not what `generate` writes, the first line that differs. Comments of Blood do not count."""
    found = []
    for name, expected in files.items():
        path = folder / name
        actual = path.read_text(encoding="utf-8", errors="surrogateescape") if path.is_file() else ""
        ours, theirs = (
            [line for line in text.splitlines() if name == wrap.SOURCE or not line.lstrip().startswith("//")]
            for text in (actual, expected)
        )
        for a, b in itertools.zip_longest(ours, theirs, fillvalue="nothing"):
            if a != b:
                found.append(f"{name}: found `{a.strip()}`, generate writes `{b.strip()}`")
                break
    return found
