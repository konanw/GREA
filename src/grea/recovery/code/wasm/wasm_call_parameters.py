"""Prove an original hidden argument is dead, never discard a live MethodInfo."""
from grea.recovery.code.wasm.wasm_record_structures import instructions, tree


def unused_entry_parameter(body, index, *, branch_joins=False):
    try:
        code, _ = instructions(body, state_constants=True, typed_locals=True, object_abi=True)
    except (ValueError, IndexError):
        return False
    if not any(row == (0x20,index) for row in code):return True
    # Loops and labelled exits need all reaching definitions, including the
    # entry path when only another predecessor assigns this register. A later
    # use of a reassigned register does not consume the original MethodInfo.
    if any(row[0] in (0x03, 0x0c, 0x0d, 0x0e) or branch_joins and row[0]==0x04 for row in code):
        from grea.recovery.code.wasm.wasm_state_ir import local_webs
        try:
            # Keep the original bound for this optional caller-side optimization.
            # Deep callees can still be lowered in full with their MethodInfo operand retained.
            _,_,webs=local_webs(tree(code,max_depth=32))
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
    same_owner = len({metadata['methods'][mi]['declaringType'] for mi,_ in choices})==1
    if len(set(identities))!=1 or len({sig[1:] for sig in signatures})!=1:return None
    if not same_owner and len(set(signatures))!=1:return None
    source=module[cb['offset']:cb['offset']+cb['bytes']]
    try:code,_=instructions(source,state_constants=True,typed_locals=True,object_abi=True)
    except (ValueError,IndexError):return None
    # No calls, memory, globals, tables or allocation. Numeric/local/control
    # operations retain the exact same body for every alias.
    if any(r[0] in (0x10,0x11,0x23,0x24) or 0x28<=r[0]<=0x40 for r in code):return None
    if same_owner:
        # Selecting another name must neither run a different type initializer
        # nor change a reflection/generic context observed by the native body.
        if (len({slot for _,slot in choices})!=len(choices)
                or len(cb.get('typeSignature',{}).get('params',()))!=len(signatures[0][2])+1
                or any(metadata['methods'][mi]['flags']&0x840 or not metadata['methods'][mi]['name'].isidentifier() for mi,_ in choices)
                or not unused_entry_parameter(source,len(signatures[0][2]),branch_joins=True)):
            return None
        selected=min(choices)
        reason='identical-pure-static-signature-and-declaring-type'
    else:
        local=[c for c in choices if metadata['types'][metadata['methods'][c[0]]['declaringType']]['namespace']==metadata['types'][owner]['namespace']]
        if len(local)!=1:return None
        selected=local[0]
        reason='identical-pure-static-source-body-and-signature'
    return dict(selected=selected,metadataMethodIndices=[c[0]for c in choices],reason=reason,source=dict(segmentSha256=identities[0][0],functionIndex=identities[0][1],sha256=identities[0][2]))


def common_static_initialization(choices, metadata):
    owners={metadata['methods'][method]['declaringType'] for method,_ in choices}
    if len(owners)==1:
        return True
    for owner in owners:
        t=metadata['types'][owner]
        if any(m['name']=='.cctor' for m in metadata['methods'][t['methodStart']:t['methodStart']+t['methodCount']]):
            return False
    return bool(owners)
