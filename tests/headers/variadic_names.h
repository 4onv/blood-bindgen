// flags: --wrap --variadic callback=i32 --variadic output=i32 --variadic local=i32 --variadic log=i32,i32 --variadic log_i32=i32 --variadic set_level=i32
// has: fn log_i32_i32(n: i32, ...arg0: i32, arg1: i32) -> i32 = "log"
// skipped: callback: variadic function that needs a wrapper
// skipped: output: variadic function that needs a wrapper
// skipped: local: variadic function that needs a wrapper
// skipped: log_i32_i32: the name is taken
// skipped: set_level_i32: the name is taken
int (*callback(int n, ...))(int);
int output(int (**out)(int), ...);
static inline int local(int n, ...) { return n; }
int log(int n, ...);
int log_i32(int n, ...);
int set_level(int n, ...);
extern int level_i32;
