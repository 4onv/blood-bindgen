// skipped: t: anonymous struct
struct foo { int x; };
typedef const struct foo const_foo;
int edit(struct foo *f);
int view(const_foo *f);
typedef const struct { int y; } t;
