// A const that a typedef, an array or the holding struct hides.
typedef const int fixed;
typedef const short triple[3];
struct flags { int a : 3; _Bool on : 1; };
struct holder { const struct flags one; const struct flags two[2]; const int id; int n : 5; };
// skipped: bits: const bit-field a
struct bits { fixed a : 3; int b; };
// skipped: scalar: const unaligned member a
struct __attribute__((packed)) scalar { char tag; fixed a; };
// skipped: array: const unaligned member a
struct __attribute__((packed)) array { char tag; const int a[2]; };
// skipped: pointers: const unaligned member a
struct __attribute__((packed)) pointers { char tag; void *const a[2]; };
// skipped: named: const unaligned member a
struct __attribute__((packed)) named { char tag; triple a; };
int f(struct holder *h, struct bits *b, struct scalar *s, struct array *a, struct pointers *p, struct named *n);
