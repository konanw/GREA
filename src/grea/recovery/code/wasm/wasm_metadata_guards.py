"""Recognize reviewed metadata guards in place in a structured instruction tree.

Only the guard's own flag reads/writes and reviewed initialization calls disappear.
Surrounding stores, calls, branches and their order remain untouched.
"""
from grea.recovery.code.wasm.wasm_state_delegates import call


def rewrite(nodes, initializer, resolve_usage, initialized):
    if not initializer:
        return nodes
    dispatch = call(initializer)

    def walk(rows, path):
        output = []
        pos = 0
        while pos < len(rows):
            head = rows[pos:pos+4]
            if (len(head) == 4 and head[0][0] == 0x41
                    and head[1:3] == [(0x2d, 0, 0), (0x45,)]
                    and head[3][0] == 0x04 and not head[3][2]):
                flag = head[0][1]
                body = head[3][1]
                addresses = []
                at = 0
                while (at < len(body) and body[at][0] == 0x41
                       and body[at+1:at+1+len(dispatch)] == dispatch):
                    addresses.append(body[at][1])
                    at += 1+len(dispatch)
                if addresses and body[at:] == [(0x41, flag), (0x41, 1), (0x3a, 0, 0)]:
                    if resolve_usage is None:
                        raise ValueError('State IR initializer lacks source usage resolver')
                    if len(initialized)+len(addresses) > 64:
                        raise ValueError('State IR metadata initializer budget exceeded')
                    # Resolve the whole guard before publishing any facts.
                    facts = [dict(address=a, usage=resolve_usage(a),
                                  guard=dict(flag=flag, path=path+[pos], dispatch=initializer))
                             for a in addresses]
                    initialized.extend(facts)
                    pos += 4
                    continue
            row = rows[pos]
            if row[0] in (0x02, 0x03, 0x04):
                row = (row[0], walk(row[1], path+[pos, 1]), walk(row[2], path+[pos, 2]))
            output.append(row)
            pos += 1
        return output

    return walk(nodes, [])
