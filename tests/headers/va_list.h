// skipped: f: va_list
// skipped: g: va_list
// skipped: h: va_list
#include <stdarg.h>
typedef va_list args_t;
int f(int n, args_t args);
int g(va_list *args);
void h(void (*log)(const char *format, args_t args));
int i(int n);
