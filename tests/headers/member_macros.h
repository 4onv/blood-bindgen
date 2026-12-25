// Like `sa_handler` in <signal.h>: the macro must not expand in the member path of a check.
struct action {
    union {
        int handler;
        long info;
    } u;
    struct {
        int low : 3;
    } bits;
};
#define handler u.handler
#define low bits.low
int act(struct action *a);
// skipped: handler: not a value
// skipped: low: not a value
