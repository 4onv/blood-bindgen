# Changelog

## Unreleased

- `generate --wrap` binds `static inline` functions, function pointers and global variables through C wrappers.
- A callback that takes or returns a callback keeps its type instead of a `void` pointer. A function whose callback returns one that Blood cannot describe is left out.

## 0.1.0

First release, for Blood 0.0.23 on Linux x86-64.

- `generate` writes a Blood package from a C header.
- `verify` compares struct layouts and calling conventions with C.
