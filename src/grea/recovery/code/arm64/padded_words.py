"""Transfer aligned words inside one naturally laid out value, excluding padding bits."""

from dataclasses import replace


def padded_transfer(lower, op, reg, base, offset, width, leaves, regs, lines, *, live):
    """The caller has bounded the access within one complete registered record."""
    from .lowering import Value, read_reg, reg_key
    from .player_aggregates import pack_word, unpack_word

    if (op not in ("ldr", "ldur", "str", "stur") or (reg[0], width) not in (
            ("w", 4), ("x", 8), ("d", 8), ("q", 16))
            or offset % (8 if width == 16 else 4) or not live or not leaves
            or reg.startswith("d") and op.startswith("ld")):
        return False
    chunks = []
    for at in range(offset, offset + width, 8):
        chunk = [leaf for leaf in leaves if at <= leaf.offset < at + 8]
        if (not chunk or chunk[0].offset != at or chunk[-1].offset + chunk[-1].size > at + min(width, 8)
                or any(lower.layout.is_ref(leaf.kind) and (leaf.size != 8 or leaf.offset != at or at % 8) for leaf in chunk)):
            return False
        chunks.append(chunk)
    if op.startswith("ld"):
        words = []
        for chunk in chunks:
            word = pack_word(lower, chunk, [leaf.access(base) for leaf in chunk])
            lower.locals += 1
            name = f"{lower.local_prefix}{lower.locals}"
            lines.append(f"var {name} = {word.text};")
            words.append(replace(word, text=name))
        if width == 4:
            words[0] = replace(words[0], kind="uint", width=32, text=f"(uint){words[0].text}")
        regs[reg_key(reg)] = words[0] if width <= 8 else Value("vector-stack", "", 128, parts=tuple(words))
    else:
        # Both words must match their destination, including unspecified
        # padding and whole reference lanes. Validate before emitting stores.
        if width <= 8:
            value = read_reg(regs, reg)
            if reg.startswith("d"):
                # A bitwise D store can include trailing padding after a
                # complete 32-bit member. Never reinterpret this as a D load.
                if len(leaves) != 1 or leaves[0].size != 4:
                    return False
                value = replace(lower.bitcast(value, "x0"), defined_low=32)
            words = (value,)
        else:
            source = regs.get(reg_key(reg))
            if not source or source.kind != "vector-private" or source.width != 128 or len(source.parts) != 2:
                return False
            words = source.parts
        for chunk, value in zip(chunks, words, strict=True):
            start = chunk[0].offset
            mask = sum(((1 << (leaf.size * 8)) - 1) << ((leaf.offset - start) * 8) for leaf in chunk)
            defined = value.aggregate_mask | ((1 << (value.defined_low or value.width)) - 1)
            if (value.width != min(width, 8) * 8 or defined != mask
                    or value.reference_lane != lower.layout.is_ref(chunk[0].kind)):
                return False
        for chunk, value in zip(chunks, words, strict=True):
            for leaf in chunk:
                expression = unpack_word(lower, value, leaf, chunk[0].offset, storage=True)
                lines.append(f"{leaf.access(base)} = {expression};")
    lower.fields.update(field for leaf in leaves for field in leaf.path)
    lower.features.add("masked-value-word")
    return True


def inside_record(layout, owner, offset, end, leaves):
    """Exclude inter-field class gaps, overlapping definitions and partial members."""
    if layout.is_ref(owner):
        if not leaves or any(leaf.path[0] != leaves[0].path[0] for leaf in leaves):
            return False
        field = leaves[0].path[0]
        if len(leaves[0].path) == 1:
            return False
        kind, start = field.kind, field.offset
    else:
        kind, start = owner, 0
    record = layout.value_record(kind)
    return (not layout.bits[getattr(kind, "definition", kind)] & 0x10000
            and record.register_layout and start % record.alignment == 0
            and start <= offset < end <= start + record.size
            and not any(start + leaf.offset < offset < start + leaf.offset + leaf.size for leaf in record.leaves))


def clear_result(lower, reg, base, leaves, regs, lines):
    """A zero store into an output defines complete members only."""
    from .lowering import read_reg, reg_key

    if reg.startswith("q"):
        source = regs.get(reg_key(reg))
        if not source or source.kind != "simd-immediate" or source.width != 128 or source.immediate != 0:
            return False
    elif reg[0] not in "wx" or read_reg(regs, reg).immediate != 0:
        return False
    for leaf in leaves:
        lower.fields.update(leaf.path)
        lines.append(f"{leaf.access(base)} = default;")
    lower.features.add("zero-padded-result")
    return True
