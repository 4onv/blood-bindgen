// skipped on apple: bar: symbol without the _ prefix
// skipped on apple: foo: symbol without the _ prefix
int bar(int x) __asm__("bar.v1");
int foo(int x);
int foo(int x) __asm__("foo_v2");
