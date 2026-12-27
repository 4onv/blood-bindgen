// flags: --wrap
// has: fn history() -> std.ffi.MutPtr<i32> =
// skipped: private_count: static variable
// skipped: set_name: the pointer would outlive the call
// skipped: set_level: the name is taken
// skipped: set_fixed: C cannot compile the wrapper
// skipped: many: pointer to a function pointer
// skipped: log_line: variadic
#include <stdbool.h>
#include <stddef.h>

typedef int (*operation)(int);
typedef struct box { int side; } box;
struct handle;
struct fixed_box { const int side; };
enum mode { OFF, ON };

static inline int square(int x) { return x * x; }
static inline bool is_big(const box *b) { return b && b->side > 10; }
static inline box box_of(int side) { box b = {side}; return b; }
static inline void clear(void) {}
static inline size_t length(const char *s) { size_t n = 0; while (s && s[n]) n++; return n; }
static inline void log_line(const char *format, ...) { (void)format; }
operation choose(int which);
int (*choose_unnamed(void))(int);
int install(operation *slot);
void many(operation *slots, int count);

extern int counter;
extern enum mode current_mode;
extern long total;
extern const char *name;
extern const int limit;
extern box origin;
extern struct handle *active;
extern operation hook;
extern struct fixed_box fixed;
extern int history[4];
static int private_count;
static const int version = 3;
extern int level;
static inline void set_level(int value) { level = value; }
int use(struct handle *h);
