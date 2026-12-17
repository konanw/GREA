"""Relate array bounds to the exact register snapshots on an edge."""

from dataclasses import replace

from .layout import Gap
from .lowering import read_reg, unsigned


def equal_words(left, right, regs):
    """An equality edge proves only the low word, never the extension."""
    if any(v.defined_low or v.kind not in ("int", "uint") or v.immediate is not None
           for v in (left, right)):
        return
    a, b = unsigned(left, 32), unsigned(right, 32)
    for key, value in regs.items():
        if (not key.startswith("g") or value.defined_low or value.kind not in ("int", "uint", "long", "ulong")
                or value.immediate is not None):
            continue
        word = unsigned(read_reg(regs, "w" + key[1:]), 32)
        if word in (a, b):
            other = right if word == a else left
            value = replace(value, equal_word=b if word == a else a)
            if other.below and other.below != value.below:
                value = replace(value, prior_bounds=value.prior_bounds | {other.below})
            regs[key] = value


def limit_biased_counter(left, right, regs):
    """Signed X(counter - bias) < SXTW(limit) on the edge bypassing a load."""
    if not left.index_origin or not right.ext32 or right.kind != "long":
        return
    source, bias = left.index_origin
    if source.counter_max is None or source.counter_max > 0xffffffff or right.defined_low:
        return
    # The difference is in [-bias, UINT_MAX], so signed subtraction cannot
    # overflow. A signed word limit is at most INT_MAX.
    for key, value in regs.items():
        if value == source:
            regs[key] = replace(value, counter_max=min(source.counter_max, 0x7ffffffe + bias))


def pair_lengths(lower, initial, bindings, regs):
    """Rebind a length carried alongside a vector to its *current* loop local."""
    from .array_elements import vector_element

    pairs = {}
    for key, local in bindings.items():
        if not local.length_of:
            continue
        owners = [k for k, v in bindings.items() if v.nonnull and vector_element(v.kind) is not None
                  and initial[k].text == local.length_of]
        if len(owners) == 1:
            owner = owners[0]
            pairs[key] = owner
            regs[key] = replace(regs[key], length_of=bindings[owner].text)
            lower.features.add("paired-array-length")
    return pairs


def check_lengths(pairs, values):
    for key, owner in pairs.items():
        length, array = values.get(key), values.get(owner)
        if not length or not array or not array.text or length.length_of != array.text:
            raise Gap("unproven array and length pair on backedge")
