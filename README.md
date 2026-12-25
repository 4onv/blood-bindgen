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
// zstd/src/zstd_tests.blood, then run `blood test` in zstd
namespace zstd

test "compress" {
    provide { C } {
        let text: [u8] = "blood blood blood blood blood blood blood blood"
        let size = std.ffi.CSize.from_u64(text.len())
        let packed: Vec<u8> = Vec.filled(C.ZSTD_compressBound(size).to_u64(), 0u8)
        let room = std.ffi.CSize.from_u64(packed.len())
        let written = C.ZSTD_compress(mut packed, room, .Some(text), size, ZSTD_CLEVEL_DEFAULT)
        assert C.ZSTD_isError(written) == 0 && written.to_u64() < text.len()
    }
}
```

## Install

You need Linux (x86-64 or arm64) or macOS (arm64), Python 3.11 or newer, clang, and Blood 0.0.21 to 0.0.23. Bindings
describe the platform that generated them: generate them again on each one.

```sh
pip install git+https://github.com/DiegoCraft26/blood-bindgen
```

## Why verify

A wrong binding often compiles, and then corrupts memory. `blood check` cannot see that, and it ignores the signature
of an external function that nobody calls. `verify` compares the bindings with C:

- **Structs.** C fills every field with a distinct value, and Blood reads it back.
- **Functions.** Blood and clang both compile a declaration of every function, and `verify` compares how they pass
  each argument and result.

It does not need the compiled library. C also computes all constants, and Blood compares each one, floats bit by bit.

## Use

```
blood-bindgen generate HEADER --name NAME -o DIR [--lib LIB] [--allow GLOB]
                       [--include HEADER] [-I DIR] [-D MACRO] [--wrap]
                       [--pointer FUNCTION.PARAM] [--array FUNCTION.PARAM]
blood-bindgen verify DIR
blood-bindgen check HEADER BINDINGS.blood... [--include HEADER] [-I DIR] [-D MACRO] [--struct BLOOD=C]
```

- `generate` binds what `HEADER` itself declares. If the declarations are in headers that it includes, use
  `--allow 'prefix*'`, which then picks everything by name: SDL2 needs `--allow 'SDL_*'`.
- If the header needs another one before it, add `--include stdio.h`.
- Run `verify` from the same folder as `generate`.
- `--wrap` also binds what has no symbol or no plain signature: `static inline` functions, functions that return a
  function pointer or take a pointer to one, and global variables. `counter` is read with `C.counter()` and, unless it
  is `const`, written with `C.set_counter(x)`. The C is in `native/wrappers.c`, preprocessed: generate it on the system
  that builds it. Blood can pass a function pointer back to C, but cannot call it.

`DIR` gets `package.blood` (symbols and libraries), `src/bindings.blood` (structs, constants and the `C` service),
`report.json` (what was left out, and why) and, with `--wrap`, `native/wrappers.c`. `generate` never replaces a package that
it did not write.

`generate` and `check` run nothing from the header (clang only compiles it), but `verify` builds and runs the package in
`DIR` together with C from the header, so run it only on a header and a folder that you trust.

Every command prints one JSON object on stdout, and messages for people on stderr. The exit code is 0 for success, 1 if
the bindings are wrong, and 2 for a usage error or an invalid header. Errors have `error`, `details` and `fix`.

### Check bindings written by hand

`check` compares the `extern service` declarations and `@repr(C)` structs of any Blood files with a C header. Pass
every file that declares a type the services use, as [below](#from-another-package-with-your-own-types).

The JSON has three lists: `correct`, `incorrect` and `unchecked`, with reasons. The exit code is 1 only if something is
incorrect: read `unchecked` too.

Functions are found by their symbol. A struct is paired with the C struct that the signatures put in its place, or else
by an equal or similar name: confirm a guess with `--struct Blood=C`. A correct entry says that the types agree, not who
frees a pointer or how long a buffer lives, and `not_stated` lists what was not compared. It does not see `--wrap` symbols.

### From another package, with your own types

C says `void *` or `char *` where you know more. Declare the function again with your type, list its symbol in `ffi`,
and run `check`. A Blood function needs a symbol (`@c_fn`) before C can call it. In a workspace, run `blood run app.main`:

```blood
// workspace.blood
Workspace { members: ["app", "sqlite"] }

// app/package.blood
Package {
    name: "app"
    entry: "app.main"
    ffi: Ffi { symbols: ["sqlite3_exec", "app_on_row"] }
    deps: [Dep { name: "sqlite", source: .Path { path: "../sqlite" }, allow_ffi: true }]
}

// app/main.blood
namespace app

@repr(C) @derive(Copy)
struct Rows { count: i32 }

extern service Sql {
    fn exec(
        db: Option<std.ffi.MutPtr<sqlite.sqlite3>>, sql: std.ffi.CStr,
        row: std.ffi.CFn<fn(mut Rows, i32, std.ffi.Ptr<std.ffi.Ptr<u8>>, std.ffi.Ptr<std.ffi.Ptr<u8>>) -> i32>, mut rows: Rows, error: Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>,
    ) -> i32 = "sqlite3_exec"
    @c_symbol("app_on_row")
    fn on_row() -> std.ffi.CFn<fn(mut Rows, i32, std.ffi.Ptr<std.ffi.Ptr<u8>>, std.ffi.Ptr<std.ffi.Ptr<u8>>) -> i32>
}

@c_fn("app_on_row")
fn on_row(mut rows: Rows, columns: i32, values: std.ffi.Ptr<std.ffi.Ptr<u8>>, names: std.ffi.Ptr<std.ffi.Ptr<u8>>) -> i32 {
    rows.count += 1
    0
}

pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {
    provide { sqlite.C, Sql } {
        let db: Option<std.ffi.MutPtr<sqlite.sqlite3>> = .None
        assert sqlite.C.sqlite3_open(.Some(c":memory:"), mut db) == sqlite.SQLITE_OK
        let rows = Rows { count: 0 }
        assert Sql.exec(db, c"select 4 union all select 5", Sql.on_row(), mut rows, .None) == sqlite.SQLITE_OK
        std.sys.Stdio.write_out("${rows.count} rows\n")?
        assert sqlite.C.sqlite3_close(db) == sqlite.SQLITE_OK
    }
}
```

```console
$ blood-bindgen check /usr/include/sqlite3.h app/main.blood sqlite/src/bindings.blood
```

The programs in [examples](examples) also read text and feed `z_stream`.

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
| Output `T **` | `mut x: Option<std.ffi.MutPtr<T>>` |
| Function pointer | `Option<std.ffi.CFn<fn(...) -> R>>` |
| Any other pointer | `Option<std.ffi.MutPtr<T>>`, or `Ptr<T>` if it is `const` |

A union is a `@repr(C, union)` struct: build it with one field, as in `number { f: 1.5 }`. Blood asks for
`std.Unsafe` to read a `bool`, a struct or a union out of it.

A struct or union without a name is named after where it is: the type of `in` in `outer` is `outer_in`. The members of
an anonymous `struct { int d; };` join the parent, as in C, if it is of the same kind and no field moves. Otherwise they are in `anon0`.
C comments become `///` docs.

A C declaration does not say what a pointer means, so in doubt it stays C's pointer, `Ptr<T>` or `MutPtr<T>`. A struct
is lent unless C returns it, three or more structs start with it, it is `const` and mostly function pointers, or it
holds pointers and some function can write to it. A pointer next to an integer named like a count, or with a plural
name, is a slice; a mutable `void *` needs that count after it, or before it and not after another pointer, in a
function that does not return a pointer. One struct stays C's pointer next to a count behind a pointer, or when the
result may point into it. `T **` is one output pointer unless it is `const`, unnamed, plural, or next to a count: of
elements, not bytes and not taken by a `void *` or number pointer before it, or behind a pointer. In a function that
frees, mutable pointers to anything but a struct are C's.

A wrong guess about lending is one flag away. `--pointer FUNCTION.PARAM` passes C's pointer and `--array FUNCTION.PARAM`
lends a slice (not of pointers). Both take globs, can be repeated, are repeated by `verify`, and fail if they match
nothing. `--pointer` wins over `--array`:

```console
$ blood-bindgen generate /usr/include/zlib.h --name zlib --lib z -o zlib --pointer 'compress*.source' --array 'crc32.buf'
```

C remembers the address of a `z_stream` or a `uv_timer_t`, so make it in C memory, with `calloc`. The
[zlib](examples/zlib/main.blood) and [libuv](examples/libuv/main.blood) examples do.

For a `const` parameter, `opt.map { move p => std.ffi.Ptr.as_const(p) }` turns an `Option<MutPtr>` into its
`Option<Ptr>`. A string constant is a `str`: pass `std.ffi.CStr.from_str(X)?`, with `std.mem.Arena` provided.

`.None` is NULL: to have C fill a struct, pass a variable, `let s = Option.Some(T.zero())` and `f(mut s)`.
`T.zero()` sets every member to zero (in a union, the first one).

## Limits

- `verify` proves that both sides agree on layouts and calls. It cannot know who frees a pointer, how long C keeps
  one, or if a rule above guessed wrong. Read the documentation of the C library.
- Blood frees a buffer or a string after its last use. If C keeps the address of one, as `sqlite3_bind_text` with
  `SQLITE_STATIC` does, use C memory or `defer` a use of it.
- `std.ffi.MutPtr.from_raw<T>(a.raw())` turns an `Address` back into a pointer: it needs `std.Unsafe`, and `ffi: Ffi {}`
  in your package. To store a callback, do the same with `f.raw()` and pass the result to `Address.of`.
- A slice that C writes cannot be NULL, and C does not know its length: pass at least what the function writes, which
  is one element for an output such as `int *count`.
- Variadic and inline functions are left out, and so are packed unions and bit-fields directly in a union. `report.json`
  lists them. A struct or union that cannot be translated still works behind a pointer.
- Bit-fields and unaligned members of packed structs are read with `T.name(s)` and written with
  `T.set_name(mut s, v)`; an array also takes an index. Structs with them cross only behind a pointer.
- Plain `char` is `u8` on Linux arm64 and `i8` elsewhere, as in C.
- On macOS, a function that `__asm__` gives a name without a leading `_` is left out.
- C++, Intel Macs and Windows are not supported yet.
- Blood changes often. With a version that is not tested, `verify` still runs, and says so if it fails.

## Tested

`verify` passes for the 9,620 functions and 906 structs that blood-bindgen binds in these 26 libraries, on CachyOS with
clang 23: ALSA, bzip2, cairo, curl, Expat, GLFW, libgit2, libjpeg, libpng, libsodium, libuv, LZ4, ncurses, OpenSSL
(EVP), Opus, PCRE2, PortAudio, Readline, SDL2, SDL3, SQLite, Vulkan, X11, xz, zlib, Zstandard. CI checks all but SDL3.
A library that does not work is the best bug report.
[Open an issue](https://github.com/DiegoCraft26/blood-bindgen/issues), or [add it to the tests](CONTRIBUTING.md).

## License

[MIT](LICENSE)
