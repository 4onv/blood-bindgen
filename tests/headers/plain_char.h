// `char` is unsigned on arm64 Linux, and these must still be C strings.
typedef struct { char tag; char name[4]; } label;
char upper(char c);
const char *title(const label *l, const char *fallback);
