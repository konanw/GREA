#include "module.h"
#include "wasm-rt-exceptions.h"
#include "wasm-rt-impl.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { u32 address, size; } Region;
typedef struct { Region range; int input; } Slot;
typedef struct { Region range; unsigned char *data; } Patch;

struct w2c_host {
    wasm_rt_memory_t *memory;
    const Slot *slots;
    size_t slot_count;
    const Patch *patches;
    size_t patch_count;
    Region stack;
    unsigned char *known;
    u32 scratch;
    u32 fuel;
    const char *reason;
    u32 detail;
};

static void fail(struct w2c_host *host, const char *reason, u32 detail) {
    host->reason = reason;
    host->detail = detail;
    wasm_rt_trap(WASM_RT_TRAP_UNREACHABLE);
}

static int contains(Region r, u64 address, u32 width) {
    return address >= r.address && address + width <= (u64)r.address + r.size;
}

static const Patch *static_region(struct w2c_host *host, u64 address, u32 width) {
    size_t low = 0, high = host->patch_count;
    while (low < high) {
        size_t mid = low + (high - low) / 2;
        if (host->patches[mid].range.address <= address) low = mid + 1;
        else high = mid;
    }
    if (low && contains(host->patches[low - 1].range, address, width))
        return &host->patches[low - 1];
    return NULL;
}

static int in_scratch(struct w2c_host *host, u64 address, u32 width) {
    if (contains(host->stack, address, width)) return 1;
    for (size_t i = 0; i < host->slot_count; i++)
        if (contains(host->slots[i].range, address, width)) return 1;
    return 0;
}

void w2c_host_guard(struct w2c_host *host, u32 base, u32 offset, u32 width, u32 write) {
    u64 address = (u64)base + offset;
    if (address + width > host->memory->size)
        fail(host, "out-of-bounds WASM memory access", base);
    if (in_scratch(host, address, width)) {
        unsigned char *known = host->known + (address - host->scratch);
        if (write) memset(known, 1, width);
        else
            for (u32 i = 0; i < width; i++)
                if (!known[i]) fail(host, "read of uninitialized scratch bytes", (u32)address + i);
        return;
    }
    if (static_region(host, address, width)) {
        if (write) fail(host, "write to read-only static memory", (u32)address);
        return;
    }
    fail(host, write ? "write outside host scratch" : "unbound WASM memory read", (u32)address);
}

void w2c_host_reject(struct w2c_host *host, u32 reason) {
    fail(host, "unsupported operation", reason);
}

void w2c_host_step(struct w2c_host *host) {
    if (!host->fuel) fail(host, "WASM loop/call budget exhausted", 0);
    host->fuel--;
}

static void read_exact(FILE *file, void *buffer, size_t size) {
    if (size && fread(buffer, 1, size, file) != size) {
        fputs("Incomplete probe input\n", stderr);
        exit(2);
    }
}

static u64 read_word(FILE *file, size_t width) {
    unsigned char data[8];
    read_exact(file, data, width);
    u64 result = 0;
    for (size_t i = 0; i < width; i++) result |= (u64)data[i] << (8 * i);
    return result;
}

static void print_bytes(const unsigned char *data, size_t width) {
    putchar(' ');
    for (size_t i = 0; i < width; i++) printf("%02x", data[i]);
}

static void print_word(u64 word, size_t width) {
    unsigned char data[8];
    for (size_t i = 0; i < width; i++) data[i] = (unsigned char)(word >> (8 * i));
    print_bytes(data, width);
}

static void print_output(struct w2c_host *host, u32 address, u32 size, const char *mask) {
    for (u32 i = 0; i < size; i++)
        if (mask[i] == '1' && !host->known[address + i - host->scratch])
            fail(host, "WASM left numeric output bytes unwritten", address + i);
}

static Patch *read_patches(FILE *file, size_t count) {
    Patch *patches = calloc(count ? count : 1, sizeof(Patch));
    if (!patches) exit(2);
    for (size_t i = 0; i < count; i++) {
        patches[i].range.address = (u32)read_word(file, 4);
        u32 size = patches[i].range.size = (u32)read_word(file, 4);
        patches[i].data = malloc(size ? size : 1);
        if (!patches[i].data) exit(2);
        read_exact(file, patches[i].data, size);
    }
    return patches;
}
