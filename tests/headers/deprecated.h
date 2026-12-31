// flags: --wrap
// has: /// Deprecated: use g
// has: /// Deprecated: use Point
// has: /// Deprecated: use max
// has: /// Deprecated.

__attribute__((deprecated("use g"))) int f(int);
int g(int);
struct __attribute__((deprecated("use Point"))) Old { int x; };
extern int limit __attribute__((deprecated("use max")));
void old(void) __attribute__((deprecated));
