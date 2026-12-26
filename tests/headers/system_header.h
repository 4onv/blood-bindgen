// flags: --wrap
// clang excuses a system header from the warnings that are errors by default.
#pragma GCC system_header
struct system_header { int x; };
static inline char *system_header_cast(long n) { char *p = n; return p; }
int system_header_use(struct system_header *a);
