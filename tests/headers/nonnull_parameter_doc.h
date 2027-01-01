// has: /// `a` must not be null.
// has: /// `b` must not be null.
// has: /// `c` must not be null.
// has: /// `p` must not be null.
__attribute__((nonnull)) int nn(const int *a, const int *b);
__attribute__((nonnull(1, 4))) int nn_some(const int *a, int flag, const int *b, const int *c);
int nn_underscore(const int * _Nonnull p, const int *q);
int nn_plain(const int *a);
#define ALL_SET __attribute__((nonnull))
int nn_macro(int *through, int count) ALL_SET;
static inline int nn_body(int *x) { int y = 1; return y; }
int nn_after(int *own __attribute__((nonnull)), int *other);
__attribute__((returns_nonnull)) int *nn_result(int *q);
// has: /// `through` must not be null.
// has: /// `own` must not be null.
// skipped: nn_body: static inline
// skipped: ALL_SET: not a value
