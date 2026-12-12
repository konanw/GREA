"""Prove bounded block exits before expressing them as native if/else.

No loops, labels, implicit branch removal or path duplication are admitted.
"""

def conditional_field_load(nodes, initialized):
    """Distribute the single terminal load to its instance and static address definitions."""
    if len(nodes)<4:return nodes,None
    block,read,load,end=nodes[-4:]
    if block[0]!=0x02 or block[2] or read[0]!=0x20 or load[0] not in range(0x28,0x36) or end!=(0x0f,):
        return nodes,None
    body=block[1]
    if len(body)!=6 or body[0][0]!=0x20 or body[1][0]!=0x04 or body[1][2]:return nodes,None
    arm=body[1][1]
    dest=(0x21,read[1])
    if (len(arm)!=5 or arm[0]!=body[0] or arm[1][0]!=0x41 or not 0<=arm[1][1]<=65535
            or arm[2:]!=[(0x6a,),dest,(0x0c,1)] or body[2][0]!=0x41
            or body[3:]!=[(0x28,2,0),(0x28,2,92),dest]):
        return nodes,None
    address=body[2][1]
    if not any(f['address']==address and f['usage']['kind']=='type-info' for f in initialized):return nodes,None
    # Each original write is followed only by the exit from this block and the
    # common read/return. Neither path can observe an intervening write or call.
    offset=arm[1][1]+load[2]
    if offset>65535:return nodes,None
    first=[arm[0],(load[0],load[1],offset)]+arm[3:]
    rewritten=[body[0],(0x04,first,[])]+body[2:-1]+[load,dest]
    return nodes[:-4]+[(0x02,rewritten,[]),read,end],dict(kind='conditional-field-load',instanceOffset=arm[1][1],
        staticTypeAddress=address,loadOpcode=load[0],memberOffset=load[2])


def guarded_string_field(rows, at):
    """The address of a field is selected only when its managed receiver is nonnull."""
    if at < 5 or rows[at+1:at+2] != [(0x28, 2, 0)]:
        return None
    receiver, offset, add, fallback, test = rows[at-5:at]
    if (receiver[0] == 0x20 and test == receiver and offset[0] == 0x41
            and 0 <= offset[1] < 4096 and add == (0x6a,) and fallback[0] == 0x41):
        return offset[1], fallback[1]


def conditional_constructors(nodes, allocators):
    """Allocate on the selected arm when a pure local chooses between two constructor calls."""
    for node in nodes:
        if node[0] in (0x02, 0x03, 0x04):
            conditional_constructors(node[1], allocators)
            conditional_constructors(node[2], allocators)
    unprocessed = len(nodes)
    for pos in range(unprocessed-1, 2, -1):
        if pos >= unprocessed:
            continue
        block = nodes[pos]
        if block[0] != 0x02 or block[2] or len(block[1]) < 4:
            continue
        cond, branch, *absent = block[1]
        if cond[0] != 0x20 or branch[0] != 0x04 or branch[2] or branch[1][-1:] != [(0x0c, 1)]:
            continue
        store = nodes[pos-1]
        if store[0] != 0x21 or store[1] == cond[1]:
            continue
        call = nodes[pos-2]
        start = pos-4
        if call[0] == 0x10:
            key = ('direct', call[1], 0)
        elif call[0] == 0x11 and call[2] == 0 and nodes[pos-3][0] == 0x41:
            key = ('indirect', nodes[pos-3][1], call[1])
            start -= 1
        else:
            continue
        # The only operation moved across the original allocation is local.get.
        # The type load and allocator still execute exactly once, before all arguments.
        if (start < 0 or key not in allocators or nodes[start][0] != 0x41
                or nodes[start+1] != (0x28, 2, 0)):
            continue
        receiver = (0x20, store[1])
        arms = (branch[1][:-1], absent)
        if not all(len(arm) >= 2 and arm[0] == receiver and arm[-1][0] in (0x10, 0x11)
                   and all(op[0] in (0x20, 0x41, 0x42, 0x43, 0x44) and op != receiver for op in arm[1:-1])
                   for arm in arms):
            continue
        # Distinct local.set nodes give the subsequent join its two reaching definitions.
        # The normal constructor lowering must bind both callees and their concrete types.
        prefixes = [[(row[0], *row[1:]) for row in nodes[start:pos]] for _ in arms]
        nodes[start:pos+1] = [cond, (0x04, prefixes[0]+arms[0], prefixes[1]+arms[1])]
        unprocessed = start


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
