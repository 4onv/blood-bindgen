typedef double off_t;
typedef unsigned long ssize_t;
typedef long size_t;
struct s { off_t a; ssize_t b; size_t c; };
size_t f(off_t a, ssize_t b, const size_t *c, struct s s);
