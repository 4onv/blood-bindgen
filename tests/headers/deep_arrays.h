// Every element of these short arrays would make a test with 32,768 reads, more than Blood compiles.
struct a { int v[8]; };
struct b { struct a v[8]; };
struct c { struct b v[8]; };
struct d { struct c v[8]; };
struct e { struct d v[8]; };
int f(struct e *x);
