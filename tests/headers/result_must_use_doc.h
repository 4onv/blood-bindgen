// flags: --std c23
// has: /// The result must be used.
// has: /// The result must be used: leaks.
// has: /// The result must be used: must check.
// has: /// Already documented.
__attribute__((warn_unused_result)) int wur(void);
int wur_msg(void) __attribute__((warn_unused_result("must check")));
[[nodiscard]] int nd(void);
[[nodiscard("leaks")]] int nd_msg(void);
/// Already documented.
[[nodiscard]] int nd_documented(void);
int plain(void);
#define MUST __attribute__((warn_unused_result))
MUST int through_macro(void);
// skipped: MUST: not a value
