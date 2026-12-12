"""Disambiguate a folded monitor release using the paired protected acquisition."""


def monitor_acquisition(rows, index, frame, resolve):
    """Read the exact receiver and lock-taken address of Monitor.Enter(object, ref bool)."""
    call = rows[index]
    if call[0] not in (0x10, 0x11):
        return None
    indirect = call[0] == 0x11
    if indirect and (call[2] != 0 or not index or rows[index - 1][0] != 0x41):
        return None
    first = index - int(indirect)
    if first < 6:
        return None
    load, receiver, address, offset, add, info = rows[first - 6:first]
    get = (0x20, frame)
    if (load != get or receiver[:2] != (0x28, 2) or address != get
            or offset[0] != 0x41 or add != (0x6A,) or info != (0x41, 0)):
        return None
    key = ('indirect', rows[first][1], call[1]) if indirect else ('direct', call[1], 0)
    acquired = resolve(key)
    if not acquired or min(receiver[2], offset[1]) < 0 or receiver[2] <= offset[1] < receiver[2] + 4:
        return None
    return receiver[2], offset[1], acquired


def relocate_monitor_release(code, owner, frame, acquisition, binding):
    """Use the Exit slot only for the destructor of the very same guarded acquisition."""
    receiver, taken, acquired = acquisition
    get = (0x20, frame)
    expected = [
        get, (0x41, taken), (0x6A,), (0x2D, 0, 0), (0x04,),
        get, (0x41, receiver), (0x6A,), (0x28, 2, 0), (0x41, 0),
    ]
    if len(code) != len(expected) + 2 or code[:-2] != expected or code[-2][0] != 0x10 or code[-1] != (0x0B,):
        return None
    function = code[-2][1]
    type_index = binding['type_index'](dict(params=[0x7f, 0x7f], results=[]))
    if type_index is None:
        return None
    found = binding['monitor_release'](owner, function, type_index)
    if found is None:
        return None
    slot, released = found
    expected_slot = ('foreign', owner, function) if owner else ('fn', function)
    if binding['slot_identity'](slot) != expected_slot:
        return None
    evidence = dict(originalInstruction=list(code[-2]), tableSlot=slot, callerTypeIndex=type_index,
                    targetSha256=released['sha256'], monitorAcquire=acquired, monitorRelease=released,
                    receiverFrameOffset=receiver, lockTakenFrameOffset=taken)
    return [*expected, (0x41, slot), (0x11, type_index, 0), code[-1]], [evidence]


def paired_lock(preparation, body, call, frame, frame_size, proof, binding):
    """Check the acquisition leads the scope and both captures stay private until release."""
    from .wasm_enumerator_loops import _touched

    receiver, taken = proof['receiverFrameOffset'], proof['lockTakenFrameOffset']
    if receiver + 4 > frame_size or taken >= frame_size or len(preparation) < 6:
        return False
    fp = (0x20, frame)
    first, second = preparation[-6:-3], preparation[-3:]
    flag = [fp, (0x41, 0), (0x3a, 0, taken)]
    saved = first if second == flag else second if first == flag else None
    if (not saved or saved[0] != fp or saved[1][0] != 0x20 or saved[1] == fp
            or saved[2] != (0x36, 2, receiver)):
        return False
    arity = 8 if call[0] == 0x11 else 7
    if len(body) < arity or body[arity - 1] is not call:
        return False
    watched = {taken, *range(receiver, receiver + 4)}
    return not _touched(body[arity:], watched, binding, frame)
