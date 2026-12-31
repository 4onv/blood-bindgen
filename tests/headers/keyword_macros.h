// flags: --wrap
// skipped: unsigned: type
// skipped: name: not a value
// The C of the checks and the wrappers must not use what the header leaves behind.
typedef struct { const unsigned *a; unsigned b; } name;
name make(name (*call)(const name *n, name m));
static inline int inlined(unsigned a) { return a; }
#define const
#define return
#define unsigned signed
#define name other
