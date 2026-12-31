// has: /// `c` is an `enum color`.
// has: /// `t` is an `enum color`.
// has: /// `a` is an `enum anon_t`.
enum color { RED, GREEN };
typedef enum color color_t;
typedef enum { A, B } anon_t;

int paint(enum color c);
int paint_typedef(color_t t);
int paint_anon(anon_t a);
int paint_count(int n);
