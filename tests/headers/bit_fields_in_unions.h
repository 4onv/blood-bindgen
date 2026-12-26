// skipped: direct: bit-field low in a union
// skipped: by_value: by-value struct with bit-fields or packed members
union reg {
    unsigned raw;
    struct { unsigned low : 4; int high : 9; } bits;
};
struct device {
    char id;
    union {
        long long whole;
        struct { unsigned on : 1; unsigned char level; };
    };
    struct { unsigned a : 3; unsigned b : 2; };
    struct { short x, y; } at[2];
    int mode : 5;
};
union direct { int all; int low : 3; };
int f(union reg *r, struct device *d, union direct *x);
int by_value(union reg r);

// A member and a bit-field, or an unaligned member, with the same name, side by side.
struct part { int id; unsigned flags : 8; };
union data { struct part part; };
struct motion { int type; int flags; union data data; };
struct __attribute__((packed)) shifted { char id; int size; };
union shift { struct shifted shifted; };
struct block { int type; int size; union shift shift; };
