// The little of the C library that uttt.c needs, for the WebAssembly build (run/build_web.py).
#include <stddef.h>
#include <stdint.h>

extern unsigned char __heap_base;
static uintptr_t heap;

// Hands out memory and never takes it back: the solver allocates its tables once.
void *calloc(size_t count, size_t size) {
    size_t bytes = (count * size + 15) & ~(size_t)15;
    if (!heap) heap = ((uintptr_t)&__heap_base + 15) & ~(uintptr_t)15;
    uintptr_t at = heap, end = at + bytes, have = __builtin_wasm_memory_size(0) * 65536u;
    if (end > have && __builtin_wasm_memory_grow(0, (end - have + 65535) / 65536) == (size_t)-1)
        return 0;
    heap = end;
    return (void *)at;      // fresh memory is already zero
}
void *malloc(size_t size) { return calloc(size, 1); }
void free(void *pointer) { (void)pointer; }

void *memset(void *to, int value, size_t n) {
    unsigned char *t = to;
    while (n--) *t++ = (unsigned char)value;
    return to;
}
void *memcpy(void *to, const void *from, size_t n) {
    unsigned char *t = to;
    const unsigned char *f = from;
    while (n--) *t++ = *f++;
    return to;
}
