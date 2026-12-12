"""Exact public static wrapper aliases for calls with no MethodInfo parameter."""
from grea.recovery.code.wasm.wasm_record_structures import instructions


def identify(body, parameter_count, *, allow_empty=False):
    # A parameterless body that is one call says nothing about which method the caller meant, except for an
    # InternalCall stub: its whole body is the call of its native implementation (`allow_empty`).
    if len(body)>96 or not (0 if allow_empty else 1)<=parameter_count<=8:return None
    try:code,local_types=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    except (ValueError,IndexError):return None
    if local_types:return None
    if code[-2:]==[(0x0f,),(0x0b,)]:code=code[:-2]+[(0x0b,)]
    prefix=[(0x20,i)for i in range(parameter_count)]
    if code[:parameter_count]!=prefix:return None
    tail=code[parameter_count:]
    if len(tail)==2 and tail[-1]==(0x0b,)and tail[0][0]==0x10:return ('direct',tail[0][1],0)
    if len(tail)==3 and tail[-1]==(0x0b,)and tail[0][0]==0x41 and tail[1][0]==0x11 and tail[1][2]==0:return ('indirect',tail[0][1],tail[1][1])
    return None


def identify_import(body, parameter_count, imported):
    """The imported function a static extern wrapper forwards every argument to, unchanged and in order.

    A wrapper that marshals (strings, delegates, structs) has other instructions and is not matched;
    the result is returned as the import produced it.
    """
    if len(body)>96 or not 0<=parameter_count<=8:return None
    try:code,local_types=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    except (ValueError,IndexError):return None
    if local_types:return None
    if code[-2:]==[(0x0f,),(0x0b,)]:code=code[:-2]+[(0x0b,)]
    if code[:parameter_count]!=[(0x20,i)for i in range(parameter_count)]:return None
    tail=code[parameter_count:]
    if len(tail)==2 and tail[1]==(0x0b,) and tail[0][0]==0x10 and tail[0][1] in imported:return ('direct',tail[0][1],0)
    return None


def private_getter_call(body):
    """The sole managed call in a parameterless getter forwarding a null MethodInfo."""
    if len(body)>32:
        return None
    try:
        code, locals_ = instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    except (ValueError,IndexError):
        return None
    if locals_ or code[:1] != [(0x41,0)] or code[-1:] != [(0x0b,)]:
        return None
    tail = code[1:-1]
    if tail[-1:] == [(0x0f,)]:
        tail = tail[:-1]
    if len(tail)==1 and tail[0][0]==0x10:
        return 'direct', tail[0][1], 0
    if len(tail)==2 and tail[0][0]==0x41 and tail[1][0]==0x11 and tail[1][2]==0:
        return 'indirect', tail[0][1], tail[1][1]
    return None


def lazy_reference_source(nodes, initializer, allocator):
    """Prove a cached reference is initialized before every normal return."""
    if nodes[-1:]==[(0x0f,)]:
        nodes=nodes[:-1]
    if len(nodes)<5 or nodes[0][0]!=0x41 or nodes[1]!=(0x28,2,0) or nodes[2][0]!=0x10:
        return None
    type_address=nodes[0][1]
    guard=initializer(type_address,nodes[2][1])
    if not guard:
        return None
    head=nodes[:3]
    # A static property may delegate after preparing its holder class.
    if len(nodes)==5 and nodes[3]==(0x41,0) and nodes[4][0]==0x10:
        return dict(forwarded=nodes[4][1],classInitialization=guard)
    base=[*head[:2],(0x28,2,92)]
    if (len(nodes)!=16 or nodes[3:6]!=base or nodes[6][:2]!=(0x28,2)
            or nodes[7]!=(0x45,) or nodes[8][0]!=0x04 or nodes[8][2]
            or nodes[9:]!=head+base+[nodes[6]]):
        return None
    yes=nodes[8][1]
    if (len(yes) not in (12,16) or yes[0][0]!=0x41 or yes[1]!=(0x28,2,0)
            or yes[2][0]!=0x10 or yes[3][0]!=0x21 or yes[4:10]!=head+base
            or yes[10:12]!=[(0x20,yes[3][1]),(0x36,2,nodes[6][2])]
            or len(yes)==16 and yes[12:]!=base+[(0x1a,)]):
        return None
    allocated=allocator(yes[0][1],yes[2][1])
    if allocated:
        return dict(address=type_address,fieldOffset=nodes[6][2],classInitialization=guard,allocation=allocated)
