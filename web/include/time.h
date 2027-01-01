// only the shorten search reads the clock, and the web page does not use it
typedef long time_t;
typedef long clock_t;
struct timespec { long tv_sec, tv_nsec; };
#define CLOCK_MONOTONIC 1
#define CLOCKS_PER_SEC 1000000
static inline int clock_gettime(int c, struct timespec *t) { (void)c; t->tv_sec = t->tv_nsec = 0; return 0; }
static inline clock_t clock(void) { return 0; }
