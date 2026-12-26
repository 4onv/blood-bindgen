// Types and constants that would get the name of another, or of something that we declare.
struct Option { int a; };
struct Option_ { int b; };
struct BindgenProbe { int c; };
struct main { int d; };
typedef struct { int e; } bindgen_s;
struct Self { int f; };
struct self { unsigned g : 1; };
typedef struct { unsigned h : 3; } bits;
enum { bindgen_get32 = 1, call_0 = 2, bindgen_call_0 = 3 };
void f(struct Option *a, struct Option_ *b, struct BindgenProbe *c, struct main *d, bindgen_s *e, struct Self *s,
       struct self *t, bits *u);
// A tag first seen in a parameter list, and names made up for types without one.
struct bindgen { struct { int a; } call_1; struct { int a; } get_8; struct { int a; } t; };
void g(struct bindgen *a, struct bindgen_get8 *b, struct bindgen_set16 *c);
typedef struct Gone { int x; } A;
int A_;
struct A { int q; };
typedef struct Bar { struct { struct A x; int z; } _; } A__b;
// skipped: A_: global variable
