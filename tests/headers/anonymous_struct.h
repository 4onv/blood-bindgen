// A nameless struct joins its parent when that moves nothing. Otherwise it gets a field and a name.
// has: an { a: 0, in: an_in { b: 0, c: 0 }, d: 0, twice: [
typedef struct {
    int a;
    struct { int b; int c; } in;
    struct { int d; };
    struct { struct { char deeper; } more; } twice[2];
} an;
int f(an *x);
// Tail padding: `after` would move into it.
struct padded { struct { int i; char c; }; char after; };
// Not where its fields would be on their own.
struct shifted { char c; struct { char x; int y; }; };
// The names that would be given are taken.
struct clash { struct { int v; } in; int anon0; struct { long l; char k; }; };
struct clash_in { char z; };
// One type, two fields. Only a pointer needs no name.
struct twins { struct { int q; } left, right; struct { int hidden; } *p; };
// has: wrapped_all { q: 0, r: 0, konst: wrapped_all_konst { s: 0 } }
struct wrapped { struct { int q; struct { int r; }; const struct { char s; } konst; } all[3]; };
// skipped: broken: bit-field low in a union
struct broken { struct { int fine; } kept; union { int low : 3; } bits; };
int g(struct padded p, struct shifted *s, struct clash c, struct twins t, struct wrapped *w, struct clash_in *i);
