// skipped: twice: static inline
// skipped: variable: global variable
// A later declaration without `inline` makes clang emit the body, which calls into the library.
int elsewhere(void);
static inline int twice(void) { return 2 * elsewhere(); }
int twice(void);
extern int variable;
struct point { int x, y; };
#define SIZE 4
