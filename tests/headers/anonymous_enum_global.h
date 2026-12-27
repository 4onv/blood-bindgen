// An anonymous enum's spelling is not a valid C type in a wrapper prototype.
// flags: --wrap
extern enum { A, B } choice;
