struct __attribute__((packed)) p { char a; int b; };
int f(struct p *x);
typedef struct __attribute__((packed)) {
    unsigned char tag; unsigned short id; long long when; float ratio; double exact; _Bool ok; char *name; int list[3];
} record;
// has: fn record.list(s: record, i: u64) -> i32 requires i < 3
struct __attribute__((packed)) bits { char a; int b : 30; unsigned c : 27; long d : 61; _Bool e : 1; };
struct __attribute__((packed)) even { int a; int b; };
struct __attribute__((packed)) odd { long a; char b; };
#pragma pack(push, 2)
struct two { char a; int b; long c; char d; };
#pragma pack(pop)
struct holder { struct p p[2]; int n; struct odd o; };
int g(record *r, struct bits *b, struct even *e, struct two *t, struct holder *h);
// skipped: h: by-value struct with bit-fields or packed members
int h(struct p x);
// skipped: outer: unaligned member in
struct inner { int x; };
struct __attribute__((packed)) outer { char a; struct inner in; };
