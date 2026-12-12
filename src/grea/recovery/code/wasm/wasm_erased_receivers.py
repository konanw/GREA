"""Give an instance call back the receiver the compiler replaced with a meaningless word.

`a.Instance.Check(x)` evaluates the receiver; when `Check` never reads `this`, the optimizer drops the value and
passes any word in its place:

    g(); drop; ...; f(<constant>, x, ..)      ->      t = g(); ...; f(t, x, ..)

The rewrite needs the callee to be an instance method that provably ignores its receiver word, the dropped
value to come directly from a call, and nothing but constant moves and block openings between the drop and the
call's operands. The receiver's type is still checked where the call is lowered.
"""

PURE = (0x41, 0x42, 0x21, 0x02)


def rebind(code, first_free, calls, ignores_receiver):
    """Return (code, added i32 locals, proofs)."""
    rows = list(code)
    edits, proofs = {}, []
    for at, row in enumerate(rows):
        if row[0] != 0x10:
            continue
        try:
            target = calls(('direct', row[1], 0))
        except ValueError:
            continue
        if (not target or target.get('static') or target.get('invoker') or target.get('constructor')
                or target.get('callAdapter') or target.get('forwardedCall') or 'parameters' not in target
                or target['result'].get('components') or target['result'].get('frameValueBytes')):
            continue
        count = 1 + len(target['parameters']) + int(target.get('methodInfoParameter') is not False)
        first = at - count
        if first < 1 or rows[first][0] != 0x41 or any(r[0] not in (0x20, 0x41, 0x42, 0x43, 0x44) for r in rows[first + 1:at]):
            continue
        drop = first - 1
        while drop > 0 and rows[drop][0] in PURE and (rows[drop][0] != 0x21 or rows[drop - 1][0] in (0x41, 0x42)):
            drop -= 1
        if drop < 1 or rows[drop] != (0x1a,) or rows[drop - 1][0] not in (0x10, 0x11) or drop in edits:
            continue
        evidence = target.get('evidence') or {}
        if not ignores_receiver(evidence.get('segmentSha256'), evidence.get('functionIndex'), evidence.get('sha256'), 0):
            continue
        local = first_free + len(proofs)
        edits[drop] = (0x21, local)
        edits[first] = (0x20, local)
        proofs.append(dict(kind='erased-receiver-rebound', metadataMethodIndex=target['metadataMethodIndex'],
                           discardedWord=rows[first][1], source=evidence))
    if not proofs:
        return code, 0, []
    return [edits.get(n, row) for n, row in enumerate(rows)], len(proofs), proofs
