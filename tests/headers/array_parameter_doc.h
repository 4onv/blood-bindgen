// has: /// `sig` needs at least 64 elements.
// has: /// C declares `key` with 32 elements.
// has: /// C declares `m` with 3 elements.
// has: /// `one` needs at least 1 element.
// has: /// C declares `id` with 16 elements.
typedef unsigned char uuid[16];
typedef struct { int limb; } number[1];

int sign(unsigned char sig[static 64], const unsigned char key[32]);
int matrix(double m[3][4]);
int first(const int one[static 1]);
int parse(uuid id);
int negate(number n);
int open_ended(const int items[], int count);
