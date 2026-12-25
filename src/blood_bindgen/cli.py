"""Commands. stdout is one JSON object, except for --help; stderr is for people.

Exit codes: 0 success, 1 verification failed or wrong bindings, 2 usage error or invalid header.
"""

import argparse
import json
import pathlib
import sys
from collections import Counter

from . import blood
from .model import Failure


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Failure("usage error", f"run `{self.prog} --help`", [message])


def arguments(argv):
    parser = Parser(prog="blood-bindgen", description="Generate Blood bindings from a C header and check them.")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)
    g = commands.add_parser("generate", help="write a Blood package for a C header")
    g.add_argument("header")
    g.add_argument("--name", required=True, help="Blood namespace of the package")
    g.add_argument("--lib", action="append", default=[], help="library to link (repeatable)")
    g.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="GLOB",
        help="bind only the names that match, from any included header (repeatable)",
    )
    g.add_argument("-I", dest="include", action="append", default=[], metavar="DIR")
    g.add_argument("-D", dest="define", action="append", default=[], metavar="X")
    g.add_argument(
        "--include",
        dest="before",
        action="append",
        default=[],
        metavar="HEADER",
        help="header to include first (repeatable)",
    )
    fix = {"action": "append", "default": [], "metavar": "FUNCTION.PARAM"}
    g.add_argument("--pointer", **fix, help="pass as C's own pointer (glob, repeatable)")
    g.add_argument("--array", **fix, help="lend as a slice (glob, repeatable)")
    g.add_argument("--wrap", action="store_true", help="add C wrappers for static inline functions, variables, ...")
    g.add_argument("-o", dest="out", required=True, metavar="DIR")
    v = commands.add_parser("verify", help="check a generated package against the C header")
    v.add_argument("dir")
    c = commands.add_parser("check", help="compare hand-written Blood declarations with the C header")
    c.add_argument("header")
    c.add_argument("bindings", nargs="+", metavar="BINDINGS.blood")
    c.add_argument("-I", dest="include", action="append", default=[], metavar="DIR")
    c.add_argument("-D", dest="define", action="append", default=[], metavar="X")
    c.add_argument("--include", dest="before", action="append", default=[], metavar="HEADER")
    c.add_argument("--struct", action="append", default=[], metavar="BLOOD=C", help="pair two structs (repeatable)")
    return parser.parse_args(argv)


def read(options: dict, docs: bool = True):
    try:
        from .header import Reader  # here, so a broken libclang is reported as JSON
    except ImportError as e:
        raise Failure("libclang is not available", "pip install libclang", [str(e)]) from e
    reader = Reader(
        options["header"],
        options["allow"],
        options["include"],
        options["define"],
        options["before"],
        options["name"] if options.get("wrap") else None,
        *(options.get(k, []) for k in ("pointer", "array")),
    )
    return reader, reader.read(docs)


def generate(a) -> dict:
    if not blood.valid_name(a.name):
        raise Failure(
            "invalid --name", "use letters, digits and _, not starting with a digit, and no Blood keyword", [a.name]
        )
    options = {k: v for k, v in vars(a).items() if k not in ("command", "out")}
    reader, lib = read(options)
    if not (
        lib.functions or lib.structs or lib.opaque or lib.constants or any(s["kind"] != "macro" for s in lib.skipped)
    ):
        raise Failure(
            "nothing to bind",
            "the declarations may be in an included header: name them with --allow 'prefix*'",
            [reader.header],
        )
    if not a.lib and lib.functions:
        print("blood-bindgen: no --lib, so the package links no library (only libc is there)", file=sys.stderr)
    files, report = blood.package(a.name, reader.header, reader.cflags, a.lib, lib)
    files["report.json"] = json.dumps({**report, "options": options}, indent=1) + "\n"
    blood.publish(pathlib.Path(a.out), files)
    return {**report, "skipped": dict(Counter(s["kind"] for s in report["skipped"]))}


def verify(a) -> dict:
    folder = pathlib.Path(a.dir)
    try:
        options = json.loads((folder / "report.json").read_text())["options"]
    except (OSError, ValueError, KeyError) as e:
        raise Failure("report.json not found or invalid", "pass the folder that `generate -o` wrote", [str(e)]) from e
    if not pathlib.Path(options["header"]).is_file():
        raise Failure("header not found", "run verify from the folder where you ran generate", [options["header"]])
    reader, lib = read(options, docs=False)
    return blood.verify(folder, options["name"], reader.header, reader.cflags, options["lib"], lib)


def check(a) -> dict:
    try:
        from .check import check  # here, so a broken libclang is reported as JSON
    except ImportError as e:
        raise Failure("libclang is not available", "pip install libclang", [str(e)]) from e
    return check(a.header, a.bindings, a.include, a.define, a.before, a.struct)


def main(argv=None):
    code = 0
    try:
        a = arguments(argv)
        result = {"generate": generate, "verify": verify, "check": check}[a.command](a)
        code = 1 if a.command == "check" and result["incorrect"] else 0
    except Failure as e:
        code, result = e.code, {"ok": False, "error": e.error, "details": e.details, "fix": e.fix}
    except KeyboardInterrupt:
        code, result = 130, {"ok": False, "error": "interrupted", "details": [], "fix": "run the command again"}
    except Exception as e:  # the caller always gets JSON
        code, result = (
            2,
            {
                "ok": False,
                "error": "unexpected error",
                "details": [f"{type(e).__name__}: {e}"],
                "fix": "check paths and permissions; otherwise report a blood-bindgen bug",
            },
        )
    if "error" in result:
        print(f"blood-bindgen: {result['error']}. {result['fix']}", *result["details"], sep="\n", file=sys.stderr)
    print(json.dumps(result))
    sys.exit(code)
