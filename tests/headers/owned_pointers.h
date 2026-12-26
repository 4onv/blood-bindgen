#include <stdio.h>
struct _GTypeInstance { void *g_class; };
typedef struct { struct _GTypeInstance instance; int size; } object;
typedef struct { object parent; int day; } calendar;
typedef struct { int length; } xcb_request_t;
struct spa_pod { unsigned size, type; };
void release_block_free_sized(void *block, unsigned long size);
void string_free(char *s);
void list_strfreev(char **str_array);
void XFreeNames(char **);
int choose(void **configs, int size);
int text_list(char **, int);
int calendar_day(calendar *c);
int print_to(FILE *stream);
void *request_data(const xcb_request_t *R);
int set_param(const struct spa_pod *param);
