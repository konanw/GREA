"""Instruction slices on routes from a WASM function entry to a stop site."""


def transfers(code):
    """Return non-fallthrough successors. len(code) is the normal exit."""
    stack = [-1]
    blocks, else_arms, branches, jumps = {}, {}, {}, {}
    for index, (op, *args) in enumerate(code):
        if not stack:
            raise ValueError('Trailing instructions after WASM function end')
        if op in (0x02, 0x03, 0x04):
            stack.append(index)
        elif op == 0x05:
            opener = stack[-1]
            if opener < 0 or code[opener][0] != 0x04 or opener in else_arms:
                raise ValueError('Unexpected WASM else arm')
            else_arms[opener] = index
        elif op == 0x0b:
            blocks[stack.pop()] = index
        elif op in (0x0c, 0x0d, 0x0e):
            labels = (*args[0], args[1]) if op == 0x0e else (args[0],)
            if any(label < 0 or label >= len(stack) for label in labels):
                raise ValueError('WASM branch label outside the function')
            branches[index] = tuple(stack[-1-label] for label in dict.fromkeys(labels))
        elif op == 0x00:
            jumps[index] = ()  # Trap.
        elif op == 0x0f:
            jumps[index] = (len(code),)
    if stack:
        raise ValueError('Incomplete WASM control nesting')

    for index, labels in branches.items():
        exits = tuple(label+1 if label >= 0 and code[label][0] == 0x03 else blocks[label]+1
                      for label in labels)
        jumps[index] = (index+1, *exits) if code[index][0] == 0x0d else exits
    for opener, end in blocks.items():
        if opener >= 0 and code[opener][0] == 0x04:
            otherwise = else_arms.get(opener, end)
            jumps[opener] = (opener+1, otherwise+1)
            if otherwise != end:
                jumps[otherwise] = (end+1,)
    return jumps


def entry_slice(code, targets, *, stop=()):
    """Find sites on possible entry-to-target paths, halting at each hard stop.

    Both arms of a conditional are possible. Calls may return; their effects
    and dispatch identities are considered by the caller of this analysis.
    """
    targets, stop = set(targets), set(stop)
    if any(not 0 <= index <= len(code) for index in targets):
        raise ValueError('WASM target outside its function')
    if not targets:
        return set()
    jumps = transfers(code)
    reached, forward = {0}, [0]
    previous = {}
    for index in forward:
        if index == len(code) or index in stop:
            continue
        for successor in jumps.get(index, (index+1,)):
            previous.setdefault(successor, []).append(index)
            if successor not in reached:
                reached.add(successor)
                forward.append(successor)
    matched = targets & reached
    relevant = set(matched)
    backward = list(matched)
    for index in backward:
        for predecessor in previous.get(index, ()):
            if predecessor not in relevant:
                relevant.add(predecessor)
                backward.append(predecessor)
    return relevant
