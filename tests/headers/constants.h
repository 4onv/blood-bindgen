// has: fn ALIAS() -> i32 = "now"
// skipped: ARRAY: pointer
// skipped: CALL: not a constant
// skipped: counter: global variable
// skipped: COMPLEX: unsupported number type
// skipped: DAY: depends on where it is used
// skipped: EXPORT: not a value
// skipped: GLOBAL: not a constant
// skipped: HANDLE: pointer
// skipped: HUGE_INT: unsupported number type
// skipped: HERE: depends on where it is used
// skipped: LONG_FLOAT: long double
// skipped: MY_FILE: depends on where it is used
// skipped: NAMED_STRUCT: type
// skipped: ORIGIN: struct or union value
// skipped: RAW: string that is not UTF-8
// skipped: VOID_TYPE: type
// skipped: VOID_VALUE: void expression
// skipped: WIDE: wide string
typedef unsigned char byte;
typedef signed char tiny;
typedef short half;
typedef unsigned short word;
typedef _Bool flag;
typedef word port;
typedef unsigned long long big;
typedef struct point { int x; } point;
extern int counter;
int now(void);

#define PI 3.141592653589793
#define PI_F 3.14159274f
#define THIRD (1.0 / 3)
#define NEGATIVE_ZERO -0.0
#define INFINITE (1.0f / 0.0f)
#define NOT_A_NUMBER __builtin_nan("0x123")
#define TINY_F 1e-45f
#define QUOTES "say \"hi\" \\ $HOME ${x}"
#define LINES "a\nb\r\tc\0d\x01"
#define ACCENTS "año ☃ 😀 \u200b\u2028"
// has: "año ☃ 😀 \u{200b}\u{2028}"
#define NOTHING ""
#define LETTER 'a'
#define NEWLINE '\n'
#define HIGH_CHAR '\xff'
#define BYTE ((byte)300)
#define SIGNED_BYTE ((tiny)-1)
#define HALF ((half)40000)
#define PORT ((port)-1)
#define ON ((flag)7)
#define BIG ((big)-1)

#define ALIAS now
#define DAY __DATE__
#define HERE __LINE__
#define MY_FILE __FILE_NAME__
#define ARRAY ((int[]){1, 2})
#define CALL now()
#define COMPLEX (1.0 + 2.0i)
#define EXPORT __attribute__((visibility("default")))
#define GLOBAL counter
#define HANDLE ((void *)-1)
#define HUGE_INT ((__int128)1)
#define LONG_FLOAT 1.0L
#define NAMED_STRUCT struct point
#define ORIGIN ((point){0})
#define RAW "\xff"
#define VOID_TYPE void
#define VOID_VALUE ((void)0)
#define WIDE L"x"
