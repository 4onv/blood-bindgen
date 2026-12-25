"""Pointers that real libraries showed to be easy to get wrong."""

import subprocess

import pytest
from test_cli import cli, generated, needs_blood


@pytest.mark.parametrize(
    "c, blood",
    [
        ("int f(struct s *fds, unsigned long nfds);", "@ptr mut fds: [s], nfds: std.ffi.CULong"),
        ("int f(int fd, const struct s *iov, int iovcnt);", "fd: i32, @ptr iov: Option<[s]>, iovcnt: i32"),
        ("int f(void *d, struct s *points, int npoints);", "@ptr mut points: [s], npoints: i32"),
        ("int f(void *d, struct s *, int);", "@ptr mut arg1_: [s], arg2_: i32"),
        ("int f(struct s *, int);", "mut arg0_: Option<s>, arg1_: i32"),
        ("int f(struct s *spin, int numeric);", "mut spin: Option<s>, numeric: i32"),
        ("void thing_free(char *s);", "s: Option<std.ffi.MutPtr<i8>>"),
        ("void f_free_sized(void *p, unsigned long size);", "p: Option<std.ffi.MutPtr<()>>, size: std.ffi.CULong"),
        ("int f(char **keys, char **values);", "keys: Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>, values: Option<"),
        ("int f(char **strv);", "strv: Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>"),
        ("int f(char **, int);", "arg0_: Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>, arg1_: i32"),
        ("long f(const char *s, char **, int);", "mut arg1_: Option<std.ffi.MutPtr<i8>>"),
        ("int f(void **configs, int size);", "configs: Option<std.ffi.MutPtr<std.ffi.MutPtr<()>>>, size: i32"),
        ("int f(char **contents, unsigned long *length);", "mut contents: Option<std.ffi.MutPtr<i8>>"),
        ("#include <stdio.h>\nint f(FILE *stream);", "stream: Option<std.ffi.MutPtr<__FILE>>"),
        ("const struct s **all(void); int f(const struct s *a);", "a: Option<std.ffi.Ptr<s>>"),
        ("struct spa_pod { int size; }; int f(const struct spa_pod *p);", "p: Option<std.ffi.Ptr<spa_pod>>"),
        ("int f(const struct s *R);", "R: Option<std.ffi.Ptr<s>>"),
        (
            "typedef struct { void *c; } _k; struct _GTypeInstance { _k k; }; "
            "struct o { struct _GTypeInstance i; }; int f(struct o *a);",
            "a: Option<std.ffi.MutPtr<o>>",
        ),
    ],
)
def test_what_a_pointer_means(c, blood, tmp_path):
    text, _ = generated(f"struct s {{ int x; }};\n{c}\n", tmp_path)
    assert blood in text


@pytest.mark.parametrize(
    "constructor, blood",
    [
        ("struct s *s_new(void);", "a: Option<std.ffi.MutPtr<s>>"),
        ("struct s *s_init(struct s *a);", "mut a: Option<s>"),
    ],
)
def test_constructor_next_to_the_struct(constructor, blood, tmp_path):
    (tmp_path / "dep.h").write_text(f"struct s {{ int x; }};\n{constructor}\n")
    text, _ = generated('#include "dep.h"\nvoid f(struct s *a);\n', tmp_path)
    assert f"fn f({blood})" in text


HEADER = """
typedef struct { long value; } item;
long total(item *fds, unsigned long nfds);
void draw(void *display, item *, int);
char *name_new(void);
void name_free(char *name);
void *block_new(unsigned long size);
void block_free_sized(void *block, unsigned long size);
char **names_new(void);
int names_length(char **str_array);
void names_free_strv(char **str_array);
__attribute__((weak)) int live(void);
"""

SOURCE = """
#include <stdlib.h>
#include <string.h>
#include "meaning.h"
static int count;
static void *last;
long total(item *fds, unsigned long nfds) { long t = 0; while (nfds--) t += fds[nfds].value; return t; }
void draw(void *display, item *items, int n) { while (n--) items[n].value += 1; }
char *name_new(void) { count++; return last = strdup("x"); }
void name_free(char *name) { if (name == last) count--; free(name); }
void *block_new(unsigned long size) { count++; return last = malloc(size); }
void block_free_sized(void *block, unsigned long size) { if (block == last) count--; free(block); }
char **names_new(void) {
    char **n = calloc(3, sizeof *n);
    n[0] = strdup("a"); n[1] = strdup("b"); count++;
    return n;
}
int names_length(char **n) { int i = 0; while (n[i]) i++; return i; }
void names_free_strv(char **n) { for (int i = 0; n[i]; i++) free(n[i]); free(n); count--; }
int live(void) { return count; }
"""

TESTS = """namespace meaning

test "C reads and writes every element" {
    provide { C } {
        let items: Vec<item> = Vec.filled(3, item { value: 5 })
        assert C.total(mut items, std.ffi.CULong.from_u64(3)).to_i64() == 15
        C.draw(.None, mut items, 3)
        assert items[0].value == 6 && items[2].value == 6
    }
}

test "C frees its own pointers" {
    provide { C } {
        C.name_free(C.name_new())
        let size = std.ffi.CULong.from_u64(16)
        C.block_free_sized(C.block_new(size), size)
        let names = C.names_new()
        assert C.names_length(names) == 2
        C.names_free_strv(names)
        assert C.live() == 0
    }
}
"""


@needs_blood
def test_calls(tmp_path):
    (tmp_path / "meaning.h").write_text(HEADER)
    code, out, _ = cli("generate", "meaning.h", "--name", "meaning", "-o", "out", cwd=tmp_path)
    assert (code, out["skipped"]) == (0, {}), out
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    package = tmp_path / "out"
    (package / "meaning.h").write_text(HEADER)
    (package / "meaning.c").write_text(SOURCE)
    manifest = package / "package.blood"
    manifest.write_text(manifest.read_text().replace("libs: []", 'c_sources: ["meaning.c"]'))
    (package / "src/meaning_tests.blood").write_text(TESTS)
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=package, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr

    # Sabotage: a narrower count for the array, and a wrong result of a weak function.
    bindings = package / "src/bindings.blood"
    good = bindings.read_text()
    for old, new in [("nfds: std.ffi.CULong", "nfds: u32"), ("fn live() -> i32", "fn live() -> i64")]:
        assert old in good
        bindings.write_text(good.replace(old, new))
        code, out, _ = cli("verify", "out", cwd=tmp_path)
        assert code == 1 and out["details"], out
