# blood-bindgen

Generate [Blood](https://github.com/anomalyco/blood) bindings from a C header, and verify them against C.

```console
$ blood-bindgen generate /usr/include/zstd.h --name zstd --lib zstd -o zstd
{"ok": true, "functions": 71, "structs": 4, "opaque": 4, "constants": 83, "skipped": {"macro": 10}}

$ blood-bindgen verify zstd
{"ok": true, "structs_checked": 4, "functions_checked": 71}
```

The result is an ordinary Blood package. This calls the real library:

```blood
provide { C } {
    let text: [u8] = "blood blood blood blood blood blood blood blood"
    let size = std.ffi.CSize.from_u64(text.len())
    let limit = C.ZSTD_compressBound(size)

    let packed: Vec<u8> = Vec.filled(limit.to_u64(), 0u8)
    let packed_size = C.ZSTD_compress(mut packed, limit, .Some(text), size, ZSTD_CLEVEL_DEFAULT)
}
```

## Install

You need Linux x86-64, Python 3.11 or newer, clang, and Blood 0.0.23.

```sh
pip install git+https://github.com/DiegoCraft26/blood-bindgen
```

## Why verify

A wrong binding often compiles, and then corrupts memory or reads an argument from the wrong register.
`blood check` cannot see that. It also ignores the signature of an external function that nobody calls.

`verify` compares the bindings with C:

- **Structs.** C fills every field with a distinct value, and Blood reads it back. A wrong type, order, size or sign
  fails.
- **Functions.** Blood and clang both compile a declaration of every function, and `verify` compares how they pass
  each argument and result.

It takes a second or two and does not need the compiled library. C also computes the values of all constants, and Blood compares each one, floats bit by bit.

## Use

```
blood-bindgen generate HEADER --name NAME -o DIR [--lib LIB] [--allow GLOB]
                       [--include HEADER] [-I DIR] [-D MACRO] [--wrap]
blood-bindgen verify DIR
blood-bindgen check HEADER BINDINGS.blood... [--include HEADER] [-I DIR] [-D MACRO] [--struct BLOOD=C]
```

- `generate` binds what `HEADER` itself declares. If the declarations are in headers that it includes, add
  `--allow 'prefix*'`. For example, SDL3 needs `--allow 'SDL_*'`.
- If the header needs another one before it, add `--include stdio.h`.
- Run `verify` from the same folder as `generate`.
- `--wrap` also binds what has no symbol or no plain signature: `static inline` functions, functions that return a
  function pointer or take a pointer to one, and global variables. `counter` is read with `C.counter()` and, unless it
  is `const`, written with `C.set_counter(x)`. A string variable cannot be written. The C is in `native/wrappers.c`,
  already preprocessed, so Blood needs none of your headers, `-I` or `-D`. Generate it on the system that builds it.
  Calling a wrapper of something that the libraries do not define fails at link time. Blood can pass a function pointer back to C, but cannot call it.
  `wrappers.c` includes the header, so a header that defines a global symbol gets no wrappers. A `T *` to a function
  pointer is one slot only if no integer next to it, or named like a size, may say how many there are.

`DIR` gets these files:

| File | Content |
|---|---|
| `package.blood` | The package, its symbols and the libraries to link |
| `src/bindings.blood` | Structs, constants and the `C` service |
| `report.json` | What was left out, and why |
| `native/wrappers.c` | Only with `--wrap`: C functions that Blood compiles |

Both commands print one JSON object on stdout, and messages for people on stderr. The exit code is 0 for success, 1 if
the bindings are wrong, and 2 for a usage error or an invalid header. Errors have `error`, `details` and `fix`.

### Check bindings written by hand

`check` compares the `extern service` declarations and `@repr(C)` structs of any Blood files with a C header. Pass
every file that declares a type the services use.

```console
$ blood-bindgen check raylib.h src/api.blood src/types.blood -I vendor/raylib
```

The JSON has three lists: `correct`, `incorrect` with each difference, and `unchecked` with the reason. `ok` is false,
and the exit code is 1, only if something is incorrect: read `unchecked` too.

Functions are found by their symbol. A struct is paired with the C struct that the signatures put in its place, or else
by an equal or similar name. A pair guessed from a similar name is never reported as incorrect: confirm it with
`--struct Blood=C`.

A correct entry says that the types agree. It cannot say who frees a pointer or how long a buffer lives. `not_stated`
lists what a handle, a `u64` or an untyped pointer does not say, so nothing was compared there. `check` does not run
Blood, so it does not tell you if the files compile.

### From another package

Put both packages in a workspace:

```blood
// workspace.blood
Workspace { members: ["app", "sqlite"] }

// app/package.blood
Package {
    name: "app"
    entry: "app.main"
    deps: [Dep { name: "sqlite", source: .Path { path: "../sqlite" }, allow_ffi: true }]
}
```

Names have the prefix of the package: `provide { sqlite.C } { sqlite.C.sqlite3_threadsafe() }`, `sqlite.SQLITE_OK`.

### Callbacks

A Blood function needs a symbol before C can call it. This one is for `sqlite3_exec`:

```blood
@c_fn("app_on_row")
fn on_row(
    context: Option<std.ffi.MutPtr<()>>, columns: i32,
    values: Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>, names: Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>,
) -> i32 { 0 }

extern service Callbacks {
    @c_symbol("app_on_row")
    fn on_row() -> std.ffi.CFn<fn(Option<std.ffi.MutPtr<()>>, i32, Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>, Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>) -> i32>
}
```

Add `ffi: Ffi { symbols: ["app_on_row"] }` to `app/package.blood`, provide `Callbacks` together with `sqlite.C`, and
pass `.Some(Callbacks.on_row())`. The type to write is in `bindings.blood`.

## Types

| C | Blood |
|---|---|
| `int`, `unsigned char`, `double` | `i32`, `u8`, `f64` |
| `long`, `size_t` | `std.ffi.CLong`, `std.ffi.CSize` (`from_i64`, `to_u64`, ...) |
| `long`, `size_t` in a struct | `i64`, `u64` |
| Pointer in a struct | `Address` |
| `const char *` | `Option<std.ffi.CStr>`, as in `.Some(c"text")` |
| `const T *`, `const void *` | `@ptr x: Option<[T]>`, `@ptr x: Option<[u8]>` |
| `T *` to numbers | `@ptr mut x: [T]` |
| `const struct S *`, `struct S *`, `struct S` | `x: Option<S>`, `mut x: Option<S>`, `move x: S` |
| `T **` | `mut x: Option<std.ffi.MutPtr<T>>` |
| Function pointer | `Option<std.ffi.CFn<fn(...) -> R>>` |
| Any other pointer | `Option<std.ffi.MutPtr<T>>`, or `Ptr<T>` if it is `const` |

A union is a `@repr(C, union)` struct: build it with one field, as in `number { f: 1.5 }`. Blood asks for
`std.Unsafe` to read a `bool`, a struct or a union out of it.

A struct or union without a name is named after where it is: the type of `in` in `outer` is `outer_in`. An anonymous
member without a field name, as in `struct { int d; };`, has no equivalent in Blood. Its fields join the parent, so
`s.d` works as in C, when the parent is of the same kind and no field moves. Otherwise it is the field `anon0`
(`anon1`, ...), of type `outer_anon0`.

C comments become `///` docs. One that may head a whole section is left out.

A C declaration does not say what a pointer means, so three rules decide:

- **Arrays.** `S *` or `void *` next to an integer named like a size, as in `void *dst, size_t capacity`, is a slice.
- **Structs that belong to C.** If a function returns `S *` or writes to `S **`, every `S *` stays a pointer. Blood
  never passes a copy to a function that expects the original.
- **Output pointers.** Any other `T **` is one pointer that C writes.

Some names change the answer. A struct pointer next to `nfds`, `iovcnt` or `npoints` is a slice. A function like
`thing_free` or `g_strfreev` gets C's own pointer, and so does `char **strv`, an array of strings. `FILE` and GObject
instances always belong to C.

`std.ffi.Ptr.as_const` turns a `MutPtr` into the `Ptr` of a `const` parameter.

## Limits

- `verify` proves that both sides agree on layouts and calls. It cannot know who frees a pointer, how long a buffer
  lives, or if one of the rules above guessed wrong. Read the documentation of the C library.
- `Address` can hold a pointer that came from C. To store the address of Blood memory, you need `std.Unsafe`.
- A slice that C writes cannot be NULL, and C does not know its length: pass at least what the function writes, which
  is one element for an output such as `int *count`.
- Variadic and inline functions are left out, and so are packed unions and bit-fields directly in a union. `report.json`
  lists them. A struct or union that cannot be translated still works behind a pointer.
- Bit-fields and unaligned members of packed structs are read with `T.name(s)` and written with
  `T.set_name(mut s, v)`; an array also takes an index. Their bytes are `bits0_`-like fields, and if only a bit-field
  gives the struct its alignment, every member is read and written this way. Such structs cross only behind a pointer:
  a function that takes or returns one by value is left out. Over-aligned structs stay opaque.
- C++, macOS and Windows are not supported yet.
- Blood changes often. Each release of blood-bindgen supports one version of Blood.

## Tested

`verify` passes for the 9,620 functions and 906 structs that blood-bindgen binds in these 26 libraries, on CachyOS
with clang 23. CI checks all of them except SDL3 on Ubuntu 24.04 with clang 18:

ALSA, bzip2, cairo, curl, Expat, GLFW, libgit2, libjpeg, libpng, libsodium, libuv, LZ4, ncurses, OpenSSL (EVP), Opus,
PCRE2, PortAudio, Readline, SDL2, SDL3, SQLite, Vulkan, X11, xz, zlib, Zstandard.

The [examples](examples) call SQLite, zlib and Zstandard from Blood.

A library that does not work is the best bug report.
[Open an issue](https://github.com/DiegoCraft26/blood-bindgen/issues), or [add it to the tests](CONTRIBUTING.md).

## License

[MIT](LICENSE)
