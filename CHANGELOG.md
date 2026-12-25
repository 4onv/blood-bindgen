# Changelog

## Unreleased

- Works with Blood 0.0.21 to 0.0.23. `verify` warns about any other version.
- Linux arm64 and macOS arm64, for bindings generated on each.
- Structs have `T.zero()`.
- A `const T x[4]` parameter is read-only in Blood too.
- `check` rejects a pointer or slice of `CStr`, and accepts your own struct where C takes `void *`.
- `generate` fails if only macros were skipped and nothing was bound, and says so when there is no `--lib`.
- `generate --wrap` binds `static inline` functions, function pointers and global variables through C wrappers.
- A callback that takes or returns a callback keeps its type instead of a `void` pointer. A function whose callback returns one that Blood cannot describe is left out.

## 0.1.0

First release, for Blood 0.0.23 on Linux x86-64.

- `generate` writes a Blood package from a C header.
- `verify` compares struct layouts and calling conventions with C.
