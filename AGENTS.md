# Using blood-bindgen from a coding agent

1. Run `blood-bindgen generate /usr/include/sqlite3.h --name sqlite --lib sqlite3 -o sqlite`. `--name` is the Blood
   package. `--lib` is the name for the linker, as in `-lsqlite3`.
2. Run `blood-bindgen verify sqlite`.
3. Read `sqlite/src/bindings.blood` for the exact signatures. Functions and constants keep their C names.
4. Call the library: put a test in `sqlite/src/sqlite_tests.blood` and run `blood test` in `sqlite`, or use the
   package from your own, as the programs in [examples](examples) do.

Each command prints one JSON object on stdout. If `ok` is false, read `details` and follow `fix`.
Do not edit `bindings.blood`: change the command and generate again.

[README.md](README.md) explains how C types and pointers are translated, and how to use the bindings from another
package.

If a function is missing, look for its name in `report.json`:

| `why` | What to do |
|---|---|
| `variadic`, `inline`, `static inline`, `va_list`, `function-like macro`, `array parameter`, `returns a function pointer`, `pointer to a function pointer`, `no prototype`, `calling convention` | Write a C function with a plain signature that calls it (below) |
| `union`, `packed or aligned struct`, `anonymous struct`, `const bit-field`, `unaligned member`, `const unaligned member`, `empty struct` | Write C functions that read and write the value |
| `by-value struct with bit-fields or packed members` | Write a C function that takes a pointer to it |
| `symbol without the _ prefix` | macOS only: write a C function that calls it (below) |
| `global variable`, `not a constant`, `pointer`, `struct or union value`, `long double`, `unsupported number type`, `wide string`, `string that is not UTF-8` | Write a C function that returns it |
| `function alias` | Call the function that the macro names: it is usually bound already |
| `depends on where it is used` | It uses `__LINE__`, `__FILE__` or `__DATE__`: write the value in your code |
| `name that is not ASCII` | Write the value in your code, under another name |
| `type`, `void expression`, `initializer list`, `not a value` | Nothing to bind: there is no value |
| `array variable`, `static variable`, `C cannot compile the wrapper` | With `--wrap`: write the C function yourself |
| `a macro replaces the name`, `the wrapper symbol is taken` | With `--wrap`: write a C function with another name |
| `the header defines NAME, ...` | Move the definition to a C file of the library, or write the C functions yourself |
| `the pointer would outlive the call`, `the name is taken` | With `--wrap`: there is no `set_NAME`; write it in C |

For `static inline`, function pointers and global variables, try `generate --wrap` first.

If a pointer is lent that C keeps, or an array became one value, add `--pointer FUNCTION.PARAM` or
`--array FUNCTION.PARAM` and generate again.

If the name is not there either, an included header declares it: add `--allow 'prefix*'`. Then only names that match
are bound, so give a pattern for every prefix that you need, constants too.

To write a C function, put it in a header of your own as `static inline`, and generate that header with `--wrap`. For
`deflateInit` of zlib, a function-like macro:

```c
// mine.h
#include <zlib.h>
static inline int mine_deflate_init(z_stream *stream, int level) { return deflateInit(stream, level); }
```

```sh
blood-bindgen generate mine.h --name zlib --lib z --wrap --allow 'mine_*' --allow 'deflate*' --allow 'Z_*' -o zlib
```

To check bindings that somebody wrote by hand, run `blood-bindgen check HEADER BINDINGS.blood`. An `unchecked` entry
is not a correct one.

To change blood-bindgen itself, read [CONTRIBUTING.md](CONTRIBUTING.md).
