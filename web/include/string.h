#include <stddef.h>
void *memset(void *to, int value, size_t n);
void *memcpy(void *to, const void *from, size_t n);
static inline int memcmp(const void *a, const void *b, size_t n) {
    const unsigned char *x = a, *y = b;
    for (; n; n--, x++, y++) if (*x != *y) return *x - *y;
    return 0;
}
