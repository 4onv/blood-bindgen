// skipped: half: type _Float16
// skipped: widen: type __bf16
// skipped: s: type _Float16
_Float16 half(_Float16 x);
int widen(__bf16 x);
struct s { _Float16 h; };
int use(struct s *p);
