"""--wrap: small C functions for what Blood cannot link to as the header declares it.

Each one is a Function with a `prototype` and a `body` in C. Its name stays the C name; its symbol is the wrapper's.
"""

import re
import subprocess

from . import probes
from .model import CString, Failure, Function, Param, Pointer, Record

SOURCE = "native/wrappers.c"


def typeof(t) -> str:
    """A C type that is valid before any name, also for function and array pointers."""
    return f"__typeof__({t.spelling})"


def symbol(package: str, name: str) -> str:
    return f"{package}_wrap_{name}"


def function(package: str, c, f: Function):
    """Make `f` call the C function through a wrapper."""
    f.symbol = symbol(package, f.name)
    args = [f"bindgen_{i}" for i in range(len(f.params))]
    declared = ", ".join(f"{typeof(a.type)} {n}" for a, n in zip(c.get_arguments(), args, strict=True))
    result = "void" if f.result is None else typeof(c.result_type)
    f.prototype = f"{result} {f.symbol}({declared or 'void'})"
    # The parentheses skip a function-like macro of the same name.
    f.body = f"{'' if f.result is None else 'return '}({f.name})({', '.join(args)});"


def getter(package: str, c, result) -> Function:
    s = symbol(package, c.spelling)
    return Function(c.spelling, s, [], result, f"{typeof(c.type)} {s}(void)", f"return {c.spelling};")


def setter(package: str, c, value) -> Function:
    if isinstance(value, CString):
        # Blood frees its copy of a string after the call, and C would keep the address.
        raise ValueError("the pointer would outlive the call")
    how = "move" if isinstance(value, Record) else "nullable" if isinstance(value, Pointer) else "value"
    name = f"set_{c.spelling}"
    s = symbol(package, name)
    prototype = f"void {s}({typeof(c.type)} bindgen_0)"
    return Function(name, s, [Param("value", how, value)], None, prototype, f"{c.spelling} = bindgen_0;")


def definitions(header: str, functions: list[Function]) -> str:
    """The unpreprocessed source: the header, then one wrapper per line."""
    return f'#include "{header}"\n' + "".join(f"{f.prototype} {{ {f.body} }}\n" for f in functions if f.body)


def rejected(header: str, cflags: list[str], functions: list[Function]) -> list[Function]:
    """The wrappers that C does not compile, for example an assignment to a struct with a const member."""
    wrappers = [f for f in functions if f.body]
    if not wrappers:
        return []
    r = subprocess.run(
        ["clang", "-w", "-ferror-limit=0", "-fsyntax-only", *cflags, "-x", "c", "-"],
        input=definitions(header, wrappers),
        capture_output=True,
        text=True,
    )
    if not r.returncode:
        return []
    lines = {int(n) for n in re.findall(r"^<stdin>:(\d+):\d+: (?:fatal )?error", r.stderr, re.M)}
    bad = [f for i, f in enumerate(wrappers, 2) if i in lines]
    if not bad:
        raise Failure(
            "clang could not compile the wrappers",
            "check that the header compiles on its own with clang",
            r.stderr.strip().splitlines()[-10:],
        )
    return bad


def source(header: str, cflags: list[str], functions: list[Function]) -> str:
    """native/wrappers.c. Preprocessed, because Blood compiles it without our -I, -D and --include,
    and refuses include folders outside the package."""
    return probes.preprocess(definitions(header, functions), cflags)
