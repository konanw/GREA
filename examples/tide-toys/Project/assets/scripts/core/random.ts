/** One step of a small random generator: the next state and a number from 0 up to 1. */
export function roll(state: number): { state: number; value: number } {
    const next = (state + 0x6D2B79F5) | 0;
    let mixed = Math.imul(next ^ (next >>> 15), 1 | next);
    mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed;
    return { state: next, value: ((mixed ^ (mixed >>> 14)) >>> 0) / 4294967296 };
}
