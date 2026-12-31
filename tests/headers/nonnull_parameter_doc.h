// has: /// `a` must not be null.
// has: /// `b` must not be null.
// has: /// `c` must not be null.
// has: /// `p` must not be null.
__attribute__((nonnull)) int nn(const int *a, const int *b);
__attribute__((nonnull(1, 4))) int nn_some(const int *a, int flag, const int *b, const int *c);
int nn_underscore(const int * _Nonnull p, const int *q);
int nn_plain(const int *a);
