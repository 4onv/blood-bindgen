// hand-written bindings for this header are in tests/test_check.py
#include <stddef.h>
typedef struct { float x, y; } vec;
struct rect { vec at; int width, height; char name[8]; };
typedef struct window window;
enum mode { OFF, ON };
int area(const struct rect *r);
void grow(struct rect *r, int by);
vec add(vec a, vec b);
float sum(const float *items, size_t count);
window *window_open(const char *title, enum mode mode);
void window_close(window *w);
void each(int count, void (*done)(vec v));
long ticks(void);
