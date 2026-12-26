// skipped: W: type __int128
typedef unsigned char byte;
enum __attribute__((packed)) mode { MODE_A, MODE_B };
enum __attribute__((deprecated("old"))) old { OLD = 5 };
enum bytes : byte { LAST_BYTE = 255 };
enum flags : _Bool { NO, YES };
enum wide : __int128 { W = 1 };
