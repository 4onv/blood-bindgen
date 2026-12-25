// The names of probe.c must not be those of the header.
// skipped: bindgen_make_b: not a value
struct a { int b; int s; unsigned x : 3; };
struct b { int y; };
void bindgen_make_a(struct a *a);
#define bindgen_make_b zzz
typedef struct { int z; } bindgen_round;
#define b "macro of a member"
#define s 1
#define p 2
#define v 3
#define o 4
#define out 5
#define round 6
void use(struct a *a, bindgen_round *r);
