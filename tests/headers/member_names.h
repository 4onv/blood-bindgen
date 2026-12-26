// Getters, setters and storage that would get the name of another.
struct s { unsigned a : 3; unsigned set_a : 3; unsigned set_a_ : 3; unsigned zero : 3; };
struct p { unsigned bits0_ : 3; int anon0; union { int x; float y; }; int set_x; };
struct q { unsigned x : 3; int bits0_; };
void f(struct s *a, struct p *b, struct q *c);
