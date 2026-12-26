// Blood passes the first eight bytes as an i16 or i32, and clang as more: padding that nobody reads.
struct image { unsigned short width, height; void *data; };
struct image get_image(void);
struct tag { unsigned short id; char kind; double value; };
void put_tag(struct tag t);
struct tail { long id; char on, off; };
void put_tail(struct tail t);
struct whole { int a; long b; };
struct whole get_whole(struct whole w);
struct three { short a, b, c; long d; };
struct three get_three(struct three t);
void set_image(struct image *i);
