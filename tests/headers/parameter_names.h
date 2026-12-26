// A made up name must not be that of another parameter.
void f(int, int arg0_);
// has: fn g(arg0___: i32
void g(int C, int arg0_, int arg0__);
void h(int _, int arg0_);
