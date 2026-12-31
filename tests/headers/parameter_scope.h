// skipped: by_value: anonymous struct
// skipped: IN_A_CALLBACK: not a value
// C cannot name these types outside the parameter list that defines them.
// has: fn by_pointer(a: Option<std.ffi.MutPtr<()>>) -> i32
struct outside { int a; };
int by_pointer(struct inside { int a; } *a);
int by_value(union number { int i; float f; } a);
int another(struct outside { double d; } *a);
int plain(struct outside a);
void callback(void (*call)(enum { IN_A_CALLBACK } a));
