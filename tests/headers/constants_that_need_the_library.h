// skipped: Printf: variadic
// skipped: variable: global variable
// skipped: ADDRESS: pointer
// skipped: CAST: not a constant
// skipped: printf: function alias
extern int variable;
int function(void);
int Printf(const char *format, ...);
#define ADDRESS (&variable)
#define CAST ((long)function)
#define SIZE ((int)sizeof(variable))
#define printf Printf
