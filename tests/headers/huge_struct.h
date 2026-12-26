// skipped: huge: over 256 KiB
// skipped: stored: over 256 KiB
struct huge { char a[100000000]; };
struct stored { int b : 3; char a[1000000]; };  // verify would overflow the stack of Blood
int f(struct huge *h, struct stored *s);
