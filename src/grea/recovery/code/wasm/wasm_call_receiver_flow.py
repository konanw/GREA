"""Non-null local reads from structured WASM zero tests."""


def checked_local_reads(nodes):
    """Return reads whose local was checked on every path since its last write.

    This proof only uses integer branch conditions. The call binder separately
    proves that the checked local contains a managed reference.
    """
    checked, unchecked = set(), set()

    def merge(states):
        live = [s for s in states if s is not None]
        return frozenset.intersection(*live) if live else None

    def arms(rows, i, state):
        prior = rows[i-1] if i else ()
        zero_test = prior == (0x45,)
        if zero_test:
            prior = rows[i-2] if i >= 2 else ()
        if prior and prior[0] in (0x20, 0x22):
            taken, other = state | {prior[1]}, state - {prior[1]}
            return (other, taken) if zero_test else (taken, other)
        return state, state

    def walk(rows, state, labels):
        for i, row in enumerate(rows):
            if state is None:
                break
            op = row[0]
            if op == 0x20:
                (checked if row[1] in state else unchecked).add(id(row))
            elif op in (0x21, 0x22):
                state = state - {row[1]}
            elif op in (0x02, 0x04):
                exits = []
                if op == 0x02:
                    exits.append(walk(row[1], state, [exits, *labels]))
                else:
                    yes, no = arms(rows, i, state)
                    exits.append(walk(row[1], yes, [exits, *labels]))
                    exits.append(walk(row[2], no, [exits, *labels]))
                state = merge(exits)
            elif op in (0x0c, 0x0d, 0x0e):
                targets = {*row[1], row[2]} if op == 0x0e else (row[1],)
                taken, state = arms(rows, i, state) if op == 0x0d else (state, None)
                for depth in targets:
                    if 0 <= depth < len(labels):
                        labels[depth].append(taken)
            elif op in (0x00, 0x0f):
                state = None
            elif op == 0x03 or op >= 0x100:
                # Loops and rewritten control-flow regions need their own
                # transfer functions, including every entering edge.
                raise ValueError('Unsupported region for checked local reads')
        return state

    try:
        walk(nodes, frozenset(), [])
    except ValueError:
        return frozenset()
    return checked - unchecked
