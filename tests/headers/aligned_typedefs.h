// `aligned` on a typedef changes where C puts a member and how clang passes the struct.
typedef int __attribute__((aligned(2))) under;
typedef int __attribute__((aligned(8))) over;
struct lower { char c; under a; };
struct wider { over a; long b; };
struct __attribute__((packed, aligned(4))) by_pointer { float a; over b; };
union fits { over a; long b; };
// skipped: higher: packed or aligned struct
struct higher { over a; };
// skipped: either: packed or aligned union
union either { over a; char c; };
int f(struct lower *a, struct wider *b, struct by_pointer *c, union fits *d, struct higher *e, union either *g);
int g(struct wider w);
// skipped: h: by-value struct with bit-fields or packed members
int h(struct by_pointer p);
