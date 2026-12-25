// skipped: BRACE: not a value
// skipped: CLOSING: not a value
// skipped: LIST: initializer list
// skipped: OPENING: not a value
// skipped: SCALE: not a constant
// skipped: SHAPED: function-like macro
double scale(void);
#define SCALE scale()
#define CLOSING )); }}
#define AFTER_CLOSING 1
#define OPENING (
#define AFTER_OPENING 2
#define BRACE }
#define AFTER_BRACE 3
#define LIST AFTER_CLOSING, 2L
#define CONTINUED ( \
    AFTER_CLOSING | \
    /* AFTER_OPENING | */ \
    4 \
)
#define GONE 1
#undef GONE
#define SHAPED 1
#undef SHAPED
#define SHAPED(x) (x)
