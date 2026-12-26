// flags: --wrap
// skipped: café: anonymous struct
// skipped: outer: name that is not ASCII
// skipped: añadir: symbol that Blood cannot write
// skipped: ú: symbol that Blood cannot write
struct café { int a; };
struct holds { struct café in; };
struct outer { int é; };
int f(struct café *p, int ñ, struct holds h, struct outer *o);
int añadir(int a);
int ú;
