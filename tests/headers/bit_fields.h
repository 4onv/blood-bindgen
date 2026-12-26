struct flags { unsigned ready : 1; int level : 3; unsigned : 0; unsigned char mode : 2; _Bool on : 1; };
struct mixed { char tag; int low : 12; int high : 12; short plain; unsigned long long big : 40; long rest : 24; };
struct one { int a : 32; };
enum kind { K0, K1, K2 };
enum sign { MINUS = -1, PLUS = 1 };
struct kinds { enum kind k : 2; enum sign s : 2; long long all : 64; signed char c : 5; unsigned short u : 9; };
struct nested { struct flags f; struct flags list[2]; int n; };
struct gaps { char a; int : 0; char b; int : 7; char c; };
struct eight { long first; unsigned x : 3; };
int use(struct flags *a, struct mixed *b, const struct one *c, struct kinds *d, struct nested *e, struct gaps *f);
int use_more(struct eight *items, int count);
// skipped: by_value: by-value struct with bit-fields or packed members
int by_value(struct flags f);
// skipped: returned: by-value struct with bit-fields or packed members
struct nested returned(void);
// skipped: by_list: by-value struct with bit-fields or packed members
struct listed { struct flags list[2]; };
int by_list(struct listed l);
// skipped: callback: by-value struct with bit-fields or packed members
void callback(void (*f)(struct mixed m));
// skipped: fixed_bits: const bit-field a
struct fixed_bits { const int a : 3; };
struct clash { int a : 3; int set_a : 3; };
// skipped: wide: type __int128
struct wide { __int128 a : 70; };
// skipped: only_padding: empty struct
struct only_padding { int : 3; };
