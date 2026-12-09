"""Prove an original hidden argument is dead, never discard a live MethodInfo."""
from grea.recovery.code.wasm.wasm_record_structures import instructions, tree


def unused_entry_parameter(body, index):
    try:
        code, _ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except (ValueError, IndexError):
        return False
    if not any(row == (0x20,index) for row in code):return True
    # Loops and labelled exits need all reaching definitions, including the
    # entry path when only another predecessor assigns this register. A later
    # use of a reassigned register does not consume the original MethodInfo.
    if any(row[0] in (0x03, 0x0c, 0x0d, 0x0e) for row in code):
        from grea.recovery.code.wasm.wasm_state_ir import local_webs
        try:
            _,_,webs=local_webs(tree(code))
        except (ValueError,IndexError):return False
        return not any(w['local']==index and 'entry'in w['defs']for w in webs.values())
    def check(rows, assigned=False):
        for row in rows:
            if row == (0x20, index) and not assigned:
                return False
            if row[0] in (0x21, 0x22) and row[1] == index:
                assigned = True
            elif row[0] in (0x02, 0x04):
                if not check(row[1], assigned) or not check(row[2], assigned):
                    return False
            elif row[0] == 0x0f:
                return True
        return True
    return check(tree(code))


def pure_static_alias(choices, owner, metadata, raw, parameter_start, parameter_size, functions):
    import struct
    if not 1<len(choices)<=16:return None
    signatures=[];identities=[]
    for mi,slot in choices:
        m=metadata['methods'][mi];t=metadata['types'][m['declaringType']]
        if m['flags']&0x17!=0x16 or m['genericContainerIndex']>=0 or t['genericContainerIndex']>=0:return None
        params=[]
        for i in range(m['parameterStart'],m['parameterStart']+m['parameterCount']):
            if i<0 or(i+1)*12>parameter_size:return None
            params.append(struct.unpack_from('<i',raw,parameter_start+i*12+8)[0])
        signatures.append((m['name'],m['returnTypeIndex'],tuple(params)))
        cb,module,sha=functions[slot];identities.append((sha,cb['functionIndex'],cb['sha256']))
    if len(set(signatures))!=1 or len(set(identities))!=1:return None
    try:code,_=instructions(module[cb['offset']:cb['offset']+cb['bytes']],state_constants=True,typed_locals=True,object_abi=True)
    except (ValueError,IndexError):return None
    # No calls, memory, globals, tables or allocation. Numeric/local/control
    # operations retain the exact same body for every alias.
    if any(r[0] in (0x10,0x11,0x23,0x24) or 0x28<=r[0]<=0x40 for r in code):return None
    local=[c for c in choices if metadata['types'][metadata['methods'][c[0]]['declaringType']]['namespace']==metadata['types'][owner]['namespace']]
    if len(local)!=1:return None
    return dict(selected=local[0],metadataMethodIndices=[c[0]for c in choices],reason='identical-pure-static-source-body-and-signature',source=dict(segmentSha256=identities[0][0],functionIndex=identities[0][1],sha256=identities[0][2]))
