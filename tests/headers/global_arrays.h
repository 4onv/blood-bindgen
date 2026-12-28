// flags: --wrap
// has: fn table() -> std.ffi.MutPtr<i32> =
// has: fn names() -> std.ffi.Ptr<std.ffi.Ptr<
// has: fn version() -> std.ffi.Ptr<
// has: fn boxes() -> std.ffi.MutPtr<box> =
// has: fn fixed_boxes() -> std.ffi.Ptr<box> =
// has: fn hooks() -> std.ffi.MutPtr<std.ffi.MutPtr<()>> =
// has: fn weights() -> std.ffi.Ptr<f64> =
// has: fn powers() -> std.ffi.Ptr<i32> =
// has: fn grid() -> std.ffi.MutPtr<i32> =
// has: fn fixed_grid() -> std.ffi.Ptr<i32> =
// has: fn rows() -> std.ffi.Ptr<f64> =
// has: fn box_grid() -> std.ffi.MutPtr<box> =
// has: fn words() -> std.ffi.MutPtr<std.ffi.Ptr<
// skipped: mine: static variable
// skipped: labels: static variable
struct box { int side; };
typedef const double row[3];
extern int table[4];
extern const char *const names[];
extern const char version[];
extern struct box boxes[2];
extern const struct box fixed_boxes[2];
extern int (*hooks[2])(int);
extern row weights;
extern int grid[2][3];
extern const int fixed_grid[2][3];
extern row rows[2];
extern unsigned char cube[][2][4];
extern struct box box_grid[2][2];
extern const char *words[2][2];
static const int powers[3] = {1, 2, 4};
static int mine[2];
static const char *const labels[] = {"a", "b"};
