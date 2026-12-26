# Contributing

The most useful contribution is a C header that blood-bindgen gets wrong.

## Set up

Install git, clang and [Blood](README.md#install) 0.0.23. For all the tests, also install the packages in
[.github/workflows/ci.yml](.github/workflows/ci.yml). Then:

```sh
git clone https://github.com/DiegoCraft26/blood-bindgen && cd blood-bindgen
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'
pytest -rs
```

Tests that need Blood or a system library are skipped if it is missing. A skipped test is not a pass.

## Add a case

A case is one file in `tests/headers`. Reduce the header to the few lines that show the problem, and list what must be
left out:

```c
// skipped: p: packed or aligned struct
struct __attribute__((aligned(16))) p { char a; int b; };
int f(struct p *x);
```

`pytest tests/test_headers.py -k NAME` generates the bindings for `tests/headers/NAME.h` and verifies them against C.
A `// flags: ...` line adds options to `generate`. A `// skipped on x86-64:` or `// skipped on apple:` line counts only
there. Fix the problem, or open the pull request with only the failing case.

To add a library, add a line to `tests/libraries.txt`.

## Where things are

| Module | Job |
|---|---|
| `header.py` | Reads the header with libclang |
| `comments.py` | Finds the comment of each declaration |
| `model.py` | What the header declares |
| `names.py` | Names everything in Blood, without collisions |
| `wrap.py` | The C wrappers of `--wrap` |
| `blood.py` | Everything that depends on Blood's syntax or command line |
| `probes.py` | The C side of the checks |
| `abi.py` | Compares how Blood and clang pass arguments |
| `source.py` | Reads Blood files written by hand |
| `check.py` | Compares them with the header |

## Rules

- If a declaration cannot be translated correctly, leave it out and report why.
- Every fix has a test that fails without it.
- The same input gives the same output, byte for byte.
- One change per pull request.
