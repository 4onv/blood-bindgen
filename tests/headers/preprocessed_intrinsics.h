// The checks preprocess this with `clang`; a newer Blood default, such as clang 20, lacks the MMX builtins of 18.
#ifdef __x86_64__
#include <mmintrin.h>
#endif
struct point { int x, y; };
int sum(struct point *p);
