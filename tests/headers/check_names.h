// Correct bindings that `verify` took for wrong ones.
struct kinds { long kind; union { struct { int kind : 4; } bits; int raw; } u; };
struct made_up { union { int v; } a; union { int w; int anon0; } b; union { long x; }; };
union real { long l; struct { long bits4_; long b; } in; };
struct like_storage { int bits0_; union { int bits0_; float b; } u; };
union joined { struct { long a; struct __attribute__((packed)) { long b; long c; }; } in; long l; };
struct twice { struct both { union { int v; } a; union { long x; }; } a; };
struct pointer { union { long anon1; } u; void *anon1; };
struct zero_width { int n; struct { long : 0; union { int n; long l; } u; } in; };
enum flag : _Bool { OFF, ON };
int f(struct kinds *k, struct made_up *m, union real r, struct like_storage *s, union joined j, struct zero_width z, struct twice t, struct pointer *q,
      enum flag on);
