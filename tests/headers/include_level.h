// Some headers, like systemd and GTK, fail if they are compiled as the main file.
#pragma once
#if __INCLUDE_LEVEL__ == 0
#error "include this header, do not compile it"
#endif
int answer(void);
