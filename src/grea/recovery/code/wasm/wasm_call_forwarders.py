"""Exact public static wrapper aliases for calls with no MethodInfo parameter."""
from grea.recovery.code.wasm.wasm_record_structures import instructions


def identify(body, parameter_count):
    if len(body)>96 or not 1<=parameter_count<=8:return None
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
