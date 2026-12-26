// flags: --wrap
// skipped on x86-64: add: type __m256
#if __x86_64__
#include <x86intrin.h>
static inline __m256 add(__m256 a, __m256 b) { return a; }
static inline unsigned long long now(void) { return __rdtsc(); }
#endif
int f(void);
