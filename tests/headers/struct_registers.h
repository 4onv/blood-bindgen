// Blood and clang give these parts of a struct different widths, and both hold the data.
#include <stdint.h>
typedef struct { _Bool a[4]; long b; } flags;
typedef struct { float a[1]; long b; } one_float;
typedef struct { long a; int8_t b[2]; } two_bytes;
typedef struct { double a; char b[4]; } four_bytes;
typedef struct { _Bool a; uint8_t b[12]; } five_bytes;
typedef struct { uint8_t a[12]; int16_t b; } six_bytes;

void take(flags a, one_float b, two_bytes c);
void take_more(four_bytes a, five_bytes b, six_bytes c);
flags get_flags(void);
one_float get_one_float(void);
two_bytes get_two_bytes(void);
four_bytes get_four_bytes(void);
five_bytes get_five_bytes(void);
six_bytes get_six_bytes(void);
