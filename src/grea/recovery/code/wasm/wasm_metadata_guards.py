"""Recognize reviewed metadata guards in place in a structured instruction tree.

Only the guard's own flag reads/writes and reviewed initialization calls disappear.
Surrounding stores, calls, branches and their order remain untouched.
"""
from grea.recovery.code.wasm.wasm_state_delegates import call

MAX_INITIALIZERS = 1024


def equivalent_initializer(module, reviewed, actual, modules, tables, types):
    """Prove the two encodings call the same registered native function in this module."""
    def function(binding):
        index = binding['index']
        if binding['kind'] == 'indirect':
            if types[module].get(binding['typeIndex']) != dict(params=[0x7f], results=[]):
                return None
            slots = [(segment, table[index]) for segment, table in tables.items() if index in table]
            if len(slots) != 1 or slots[0][0] != module:
                return None
            index = slots[0][1]
        body = modules[module].get(index)
        if body and body['typeSignature'] == dict(params=[0x7f], results=[]):
            return index, body['sha256']
        return None

    source = function(reviewed)
    if source and source == function(actual):
        return dict(segmentSha256=module, functionIndex=source[0], sha256=source[1])
    return None


def initializer_call(rows, at, reviewed, dispatch, alias):
    if rows[at:at+len(dispatch)] == dispatch:
        return len(dispatch), reviewed, None
    if alias and at < len(rows):
        row = rows[at]
        if row[0] == 0x10:
            actual = dict(kind='direct', index=row[1], typeIndex=0)
            width = 1
        elif (row[0] == 0x41 and at+1 < len(rows)
              and rows[at+1][0] == 0x11 and rows[at+1][2] == 0):
            actual = dict(kind='indirect', index=row[1], typeIndex=rows[at+1][1])
            width = 2
        else:
            return None
        proof = alias(actual)
        if proof:
            return width, actual, proof
    return None


def standalone_class_initializers(nodes, initialized, bindings):
    """Return the type tokens of a straight-line body consisting only of registered class guards."""
    tokens = {r['address']:r['usage']['type'] for r in initialized if r['usage']['kind']=='type-info'}
    guards = []
    guarded = set()
    pos = 0
    while pos < len(nodes):
        if pos+1==len(nodes) and nodes[pos]==(0x0f,):
            break
        if (pos+2>=len(nodes) or nodes[pos][0]!=0x41 or nodes[pos+1]!=(0x28,2,0)
                or nodes[pos][1] not in tokens):
            return []
        address = nodes[pos][1]
        next_op = nodes[pos+2]
        if next_op[0]==0x10:
            td = tokens[address]
            helper = bindings.get(('direct',next_op[1],0))
            if (not helper or td.get('typeDefinitionIndex') not in helper['allowedTypes']
                    or td.get('typeKind') != 18 or td.get('byRef') or td.get('pinned')):
                return []
            guarded.add(address)
            guards.append(td)
            pos += 3
        elif address in guarded and nodes[pos+2:pos+4]==[(0x28,2,92),(0x1a,)]:
            # Loading and discarding the initialized class's static storage does not read a managed member.
            pos += 4
        else:
            return []
    return guards

def rewrite(nodes, initializer, resolve_usage, initialized, alias=None):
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
                while at < len(body) and body[at][0] == 0x41:
                    found = initializer_call(body, at+1, initializer, dispatch, alias)
                    if not found:
                        break
                    width, actual, proof = found
                    guard = dict(flag=flag, path=path+[pos], dispatch=actual)
                    if proof:
                        guard['sourceHelper'] = proof
                    addresses.append((body[at][1], guard))
                    at += 1+width
                if addresses and body[at:] == [(0x41, flag), (0x41, 1), (0x3a, 0, 0)]:
                    if resolve_usage is None:
                        raise ValueError('State IR initializer lacks source usage resolver')
                    if len(initialized)+len(addresses) > MAX_INITIALIZERS:
                        raise ValueError('State IR metadata initializer budget exceeded')
                    # Resolve the whole guard before publishing any facts.
                    facts = [dict(address=a, usage=resolve_usage(a), guard=guard) for a,guard in addresses]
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


def redundant_protected_guards(code, initializer, initialized, alias, regions):
    """A protected runtime metadata lookup is redundant when the entry already resolved that slot."""
    from .wasm_catch_regions import CAUGHT_EXCEPTION
    from .wasm_exception_regions import EXCEPTION_REGION, flatten
    from .wasm_record_structures import tree

    if not initializer or not initialized or not regions:
        return code
    known = {row['address']:row for row in initialized}
    dispatch = call(initializer)
    changed = False

    def guard(head):
        if (len(head) != 4 or head[0][0] != 0x41 or head[1:3] != [(0x2D,0,0),(0x45,)]
                or head[3][0] != 0x04 or head[3][2]):
            return False
        flag = head[0]
        rows = head[3][1]
        if (len(rows) != 5 or rows[0][0] != EXCEPTION_REGION or rows[1][0] != 0x04
                or rows[2:] != [flag,(0x41,1),(0x3A,0,0)]):
            return False
        protected, handler = rows[1][1:]
        # The handler only leaves the guard, possibly keeping the caught exception for the clause body.
        if len(handler) == 3 and handler[0][0] == CAUGHT_EXCEPTION and handler[1][0] == 0x21:
            handler = handler[2:]
        if (not protected or protected[0][0] != 0x41 or protected[0][1] not in known
                or len(handler)!=1 or handler[0][0]!=0x0C or handler[0][1]<2):
            return False
        match = initializer_call(protected,1,initializer,dispatch,alias)
        if not match or match[0] != len(protected)-1:
            return False
        _, actual, proof = match
        address = protected[0][1]
        if address <= flag[1] < address + 4:
            return False
        fact = dict(flag=flag[1],dispatch=actual,exceptionRegion=rows[0][1])
        if proof:
            fact['sourceHelper'] = proof
        known[address].setdefault('redundantProtectedGuards',[]).append(fact)
        return True

    def walk(rows):
        nonlocal changed
        out = []
        at = 0
        while at<len(rows):
            if guard(rows[at:at+4]):
                changed = True
                at += 4
                continue
            row = rows[at]
            if row[0] in (0x02,0x03,0x04):
                row = (row[0],walk(row[1]),walk(row[2]))
            out.append(row)
            at += 1
        return out

    converted = walk(tree(code))
    return flatten(converted)+[(0x0B,)] if changed else code


def merge_literal_loads(code, initialized):
    """Keep a managed string through a branch join when every incoming pointer is an initialized literal."""
    literals = {r['address'] for r in initialized if r['usage']['kind']=='string-literal'}
    if len(literals)<2:
        return code
    writes = {id(row) for n,row in enumerate(code) if n and row[0]==0x21
              and code[n-1][0]==0x41 and code[n-1][1] in literals}
    if len(writes)<2:
        return code
    from .wasm_record_structures import tree
    from .wasm_state_ir import local_webs
    _,_,webs = local_webs(tree(code))
    positions = {id(row):n for n,row in enumerate(code)}
    insert, remove = set(), set()
    for web in webs.values():
        if len(web['writes'])<2 or 'entry' in web['defs'] or not web['writes'].keys()<=writes or not web['reads']:
            continue
        loads = {positions[r]+1 for r in web['reads']}
        if all(n<len(code) and code[n]==(0x28,2,0) for n in loads):
            insert.update(positions[w] for w in web['writes'])
            remove.update(loads)
    if not insert:
        return code
    result=[]
    for n,row in enumerate(code):
        if n in insert:
            result.append((0x28,2,0))
        if n not in remove:
            result.append(row)
    return result
