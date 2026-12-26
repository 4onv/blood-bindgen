// flags: --wrap
#pragma GCC diagnostic error "-Wmissing-prototypes"
struct s { char a; int b; };
int f(struct s s);
static inline int g(void) { return 1; }
