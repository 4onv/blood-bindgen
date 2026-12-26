// skipped: memcpy: function-like macro
// skipped: strndup: function-like macro
// As in <dmalloc.h>: the checks must not include <string.h> after the header.
char *traced(const char *file, const char *text, unsigned long size);
#define strndup(text, size) traced(__FILE__, (text), (size))
#define memcpy(a, b, c) broken
#define SIZE 4
struct point { int x, y; };
