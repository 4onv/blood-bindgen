// What arm64 passes in float registers, in pairs, or behind a pointer to a copy.
typedef struct { float x; } f1;
typedef struct { float x, y, z, w; } f4;
typedef struct { double m[2][2]; } d4;
typedef struct { f1 a; float b[2]; } nested;
typedef struct { float a, b, c, d, e; } f5;
typedef struct { long a, b, c; } big;
typedef union { float f[4]; float x; } any;
f1 one(f1 x);
f4 four(f4 x, double a, double b, double c, double d, double e, f4 y, float z);
d4 square(d4 x);
nested nest(nested x);
f5 five(f5 x);
big grow(big x, int a, int b, int c, int d, int e, int f, int g, big y);
any either(any x, double a, double b, double c, double d, double e, any y);
