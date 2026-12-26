// Names that C keeps apart and Blood does not.
#define str 7
#define str_ 8
#define BindgenProbe 9
struct Bar { int x; };
enum { Bar = 1 };
int f(struct Bar *bar);
