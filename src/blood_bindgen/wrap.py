"""--wrap: small C functions for what Blood cannot link to as the header declares it.

Each one is a Function with a `prototype` and a `body` in C. Its name stays the C name; its symbol is the wrapper's.
"""

import os
import re
import subprocess

from . import names, probes, target
from .model import CString, Failure, Function, Param, Pointer, Record

SOURCE = "native/wrappers.c"


def typeof(t) -> str:
    """A C type that is valid before any name, also for function and array pointers."""
    return f"__typeof__({t.spelling})"


def symbol(package: str, name: str) -> str:
    return f"{package}_wrap_{name}"


def arguments(count: int, taken: set[str]) -> list[str]:
    """A macro of the header may be called `bindgen_0`, and a variable that a parameter must not hide."""
    return names.unique([f"bindgen_{i}" for i in range(count)], set(taken))


def function(package: str, c, f: Function, taken: set[str]):
    """Make `f` call the C function through a wrapper."""
    f.symbol = symbol(package, f.name)
    args = arguments(len(f.params), taken)
    declared = ", ".join(f"{typeof(a.type)} {n}" for a, n in zip(c.get_arguments(), args, strict=True))
    result = "void" if f.result is None else typeof(c.result_type)
    f.prototype = f"{result} {f.symbol}({declared or 'void'})"
    # The parentheses skip a function-like macro of the same name.
    f.body = f"{'' if f.result is None else 'return '}({f.name})({', '.join(args)});"


def getter(package: str, c, result) -> Function:
    s = symbol(package, c.spelling)
    return Function(c.spelling, s, [], result, f"{typeof(c.type)} {s}(void)", f"return {c.spelling};")


def setter(package: str, c, value, taken: set[str]) -> Function:
    if isinstance(value, CString):
        # Blood frees its copy of a string after the call, and C would keep the address.
        raise ValueError("the pointer would outlive the call")
    how = "move" if isinstance(value, Record) else "nullable" if isinstance(value, Pointer) else "value"
    name = f"set_{c.spelling}"
    s = symbol(package, name)
    [arg] = arguments(1, taken)
    prototype = f"void {s}({typeof(c.type)} {arg})"
    return Function(name, s, [Param("value", how, value)], None, prototype, f"{c.spelling} = {arg};")


def defined(header: str, cflags: list[str]) -> list[str]:
    """The global symbols that the header itself defines. wrappers.c, which includes it, would define them too."""
    ir = probes.compile_c(f'#include "{header}"\n', "-S", "-emit-llvm", "-O0", *cflags)
    variable = r'^@"?(?:\\01)?([\w.$]+)"? = (?:dso_local |hidden |protected |thread_local(?:\(\w+\))? |unnamed_addr )*'
    function = r'^define (?!internal|private|weak|linkonce|available_externally)[^@\n]*@"?(?:\\01)?([\w.$]+)'
    patterns = (variable + r"(?:common |global|constant|alias)", function)
    return [name for pattern in patterns for name in re.findall(pattern, ir, re.M)]


def replaced(header: str, cflags: list[str], names: list[str]) -> set[str]:
    """The names that an object-like macro turns into something else, so a wrapper would not reach them."""
    source = f'#include "{header}"\n' + "".join(f'"{n}" {n}\n' for n in names)
    try:
        lines = set(probes.preprocess(source, cflags).splitlines())
    except Failure:
        # `#pragma GCC poison` refuses a name: one by one, and `rejected` finds the wrapper that uses it.
        return set().union(*(replaced(header, cflags, [n]) for n in names)) if len(names) > 1 else set()
    return {n for n in names if f'"{n}" {n}' not in lines}


def definitions(header: str, functions: list[Function]) -> str:
    """The unpreprocessed source: the header, then one wrapper per line."""
    return f'#include "{header}"\n' + "".join(f"{f.prototype} {{ {f.body} }}\n" for f in functions if f.body)


def rejected(header: str, cflags: list[str], functions: list[Function]) -> list[Function]:
    """The wrappers that C does not compile, for example an assignment to a struct with a const member."""
    # To an object, with Blood's flags: some errors only show up in code generation, and depend on the target.
    command = ["clang", "-w", "-ferror-limit=0", "-O3", *target.codegen_flags(), "-c", "-o", os.devnull]

    def build(some):
        source = definitions(header, some)
        args = [*command, *cflags, "-x", "c", "-"]
        return subprocess.run(
            args, input=source, capture_output=True, text=True, errors="replace", timeout=probes.TIMEOUT
        )

    left, bad = [f for f in functions if f.body], []
    # Again after dropping some: an error can hide the ones of a later stage.
    while left and (r := build(left)).returncode:
        lines = {int(n) for n in re.findall(r"^<stdin>:(\d+):\d+: (?:fatal )?error", r.stderr, re.M)}
        blamed = [f for i, f in enumerate(left, 2) if i in lines]
        # An error inside an inline function of the header does not say which wrapper uses it.
        if not blamed and not build([]).returncode:
            blamed = [f for f in left if build([f]).returncode]
        if not blamed:
            raise Failure(
                "clang could not compile the wrappers",
                "check that the header compiles on its own with clang",
                r.stderr.strip().splitlines()[-10:],
            )
        bad += blamed
        left = [f for f in left if f not in blamed]
    return bad


def source(header: str, cflags: list[str], functions: list[Function]) -> str:
    """native/wrappers.c. Preprocessed, because Blood compiles it without our -I, -D and --include,
    and refuses include folders outside the package."""
    # A fixed date: `__TIME__` in an inline function must not change the file from one run to the next.
    return probes.preprocess(definitions(header, functions), cflags, {**os.environ, "SOURCE_DATE_EPOCH": "0"})
