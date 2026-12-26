typedef struct { int a; union { int i; float f; }; } au;
int f(au *x);
au *mk(void);
// A nameless union in a union joins it; a struct in a union stays together.
union flat { char c; union { int i; double d; }; struct { short lo, hi; }; };
struct tagged {
    int tag;
    union {
        struct { float x, y; } point;
        union { long l; unsigned char raw[12]; } value;
        struct { int w; union { int h; float g; }; };
    };
    union { char z; } named;
};
int g(union flat f, struct tagged *t);
// clang gives both the same USR.
struct speeds {
    union { unsigned in; unsigned input; };
    union { unsigned out; unsigned output; };
};
int set_speeds(struct speeds *s);
