struct item { int fd; short events; };
int wait_for(struct item *fds, unsigned long nfds, int timeout);
int write_all(int fd, const struct item *iov, int iovcnt);
int add_entries(void *context, const struct item *entries);
void draw(void *display, struct item *, int);
