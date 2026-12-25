// C names that mean something in the bindings or in the checks.
enum __attribute__((packed)) tiny { TINY_A, TINY_B = 100 };
struct s { int a : 3; float f; };
struct v { _Bool i : 1; struct s s; };
struct t { char c; int set_t : 4; enum tiny e; };
struct __attribute__((packed)) i { char tag; float f32; double f64; float f; double d; int _; };
struct u { unsigned _ : 3; };
union w { int _; float f32; };
int use(struct s *a, struct v *b, struct t *c, struct i *d, struct u *e, union w *g);
