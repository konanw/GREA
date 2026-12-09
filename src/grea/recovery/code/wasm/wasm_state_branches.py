"""Prove bounded block exits before expressing them as native if/else.

No loops, labels, implicit branch removal or path duplication are admitted.
"""

def normalize(nodes):
    def has_jump(rows):
        return any(r[0] in (0x0c,0x0d,0x0e,0x03) or
                   r[0] in (0x02,0x04) and (has_jump(r[1]) or has_jump(r[2])) for r in rows)
    out=[]
    for row in nodes:
        op=row[0]
        if op==0x04:
            out.append((op,normalize(row[1]),normalize(row[2])))
        elif op==0x02:
            body=row[1]
            levels=[body]
            while levels[-1] and levels[-1][0][0]==0x02:
                levels.append(levels[-1][0][1])
            inner=levels[-1]
            if len(levels)>1 and inner and inner[-1][0]==0x0e:
                dispatch=inner[-1];cases=[level[1:]for level in reversed(levels[:-1])]
                # A case may short-circuit to the common outer join. Rebase
                # only direct conditional exits to a fresh local block; retain
                # function returns and never duplicate a fallthrough case.
                if dispatch[1]!=tuple(range(len(cases))) or dispatch[2]!=len(cases) or has_jump(inner[:-1]) or any(c[-1:]!=[(0x0f,)]for c in cases[:-1]):
                    raise ValueError('State dispatch exits/fallthrough are unproved')
                rebased=[]
                for i,c in enumerate(cases):
                    expected=len(cases)-i-1
                    local=[(0x0d,0)if r==(0x0d,expected)else r for r in c]
                    if any(has_jump([r])for r in c if r!=(0x0d,expected)):raise ValueError('State dispatch case has another jump target')
                    rebased.append(normalize([(0x02,local,[])]))
                out.extend(normalize(inner[:-1]));out.append((0x100,rebased));continue
            # A direct br_if 0 exits this void block. Keep the condition at its
            # original position and lower only the suffix into a negated if.
            # Recurse to support multiple short-circuit exits without duplicating
            # statements or evaluating the suffix on an exited path.
            direct=next((i for i,r in enumerate(body)if r==(0x0d,0)),None)
            if direct is not None:
                prefix=body[:direct];suffix=body[direct+1:]
                if has_jump(prefix):raise ValueError('Conditional block exit prefix has another jump')
                out.extend(normalize(prefix));out.append((0x45,));out.append((0x04,normalize([(0x02,suffix,[])]),[]));continue
            if not has_jump(body):
                out.extend(normalize(body));continue
            exits=[i for i,r in enumerate(body) if r[0]==0x04 and not r[2] and r[1][-1:]==[(0x0c,1)]]
            if len(exits)!=1:raise ValueError('Object IR block exit shape is unproved')
            at=exits[0];prefix=body[:at];yes=body[at][1][:-1];no=body[at+1:]
            if any(has_jump(x) for x in (prefix,yes,no)):
                raise ValueError('Object IR block has additional jump targets')
            out.extend(normalize(prefix));out.append((0x04,normalize(yes),normalize(no)))
        else:out.append(row)
    return out
