// flags: --variadic say=i32 --variadic say=str,f64 --variadic trace=ptr,u64 --variadic taken=i32
// has: fn say_i32(format: Option<std.ffi.CStr>, level: i32, ...arg0: i32) -> i32 = "say"
// has: fn say_str_f64(format: Option<std.ffi.CStr>, level: i32, ...arg0: Option<std.ffi.CStr>, arg1: f64) -> i32 = "say"
// has: fn trace_ptr_u64(arg0: i32, ...arg0_: Option<std.ffi.MutPtr<()>>, arg1: u64) = "trace"
// skipped: other: variadic
// skipped: taken_i32: the name is taken
int say(const char *format, int level, ...);
void trace(int arg0, ...);
void other(int n, ...);
void taken(int n, ...);
int taken_i32(void);
