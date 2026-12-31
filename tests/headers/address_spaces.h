// skipped: f: type __attribute__((address_space(1))) int
// skipped: s: type __attribute__((address_space(1))) int
int f(int __attribute__((address_space(1))) *p);
typedef struct { int __attribute__((address_space(1))) *p; } s;
void g(s *x);
