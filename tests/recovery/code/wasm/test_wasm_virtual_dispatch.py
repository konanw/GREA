"""IL2CPP invoker templates are recognized only in their exact shape."""
from grea.recovery.code.wasm.wasm_virtual_dispatch import recognize

# VirtActionInvoker0(slot, obj): vtable fast path, lookup 1479 slow path.
VIRTUAL=('010' '17f' '2001280200' '2102' '0240' '20022d00bb01' '412071' '0440'
         '2002' '2000' '410374' '6a' '41bc01' '6a' '2100' '0c01' '0b'
         '20002001' '10c70b' '2100' '0b'
         '2001' '2000280204' '2000280200' '24032303' '110000' '0b')
# InterfaceActionInvoker1(slot, itf, obj, a): GetInterfaceInvokeData(obj, itf, slot).
INTERFACE='00' '200220012000' '10e80b' '2100' '2002' '2003' '2000280204' '2000280200' '24032303' '110100' '0b'
# VirtFuncInvoker0 returning a struct: (sret, slot, obj).
STRUCT=('01017f' '2000' '2103' '2002280200' '2100' '0240' '20002d00bb01' '412071' '0440'
        '2000' '2001' '410374' '6a' '41bc01' '6a' '2101' '0c01' '0b'
        '20012002' '10c70b' '2101' '0b'
        '2003' '2002' '2001280204' '2001280200' '24032303' '110100' '0b')


def test_exact_virtual_interface_and_struct_return_templates():
    v=recognize(bytes.fromhex(VIRTUAL),dict(params=[0x7f,0x7f],results=[]))
    assert v==dict(kind='virtual',arguments=[],results=[],structReturn=False,lookup=1479,typeIndex=0)
    i=recognize(bytes.fromhex(INTERFACE),dict(params=[0x7f]*4,results=[]))
    assert i['kind']=='interface' and i['arguments']==[0x7f] and i['lookup']==1512
    s=recognize(bytes.fromhex(STRUCT),dict(params=[0x7f]*3,results=[]))
    assert s['kind']=='virtual' and s['structReturn'] and s['arguments']==[]


def test_changed_layout_argument_order_or_tail_is_not_an_invoker():
    sig=dict(params=[0x7f,0x7f],results=[])
    assert recognize(bytes.fromhex(VIRTUAL.replace('41bc01','41c001')),sig) is None   # vtable offset
    assert recognize(bytes.fromhex(VIRTUAL.replace('412071','411071')),sig) is None   # initialized bit
    assert recognize(bytes.fromhex(VIRTUAL.replace('20002001' '10c70b','20012000' '10c70b')),sig) is None
    assert recognize(bytes.fromhex(VIRTUAL[:-2]+'1a0b'),sig) is None
    swapped=INTERFACE.replace('2002' '2003' '2000280204','2003' '2002' '2000280204')
    assert recognize(bytes.fromhex(swapped),dict(params=[0x7f]*4,results=[])) is None
    assert recognize(bytes.fromhex(VIRTUAL),dict(params=[0x7e,0x7f],results=[])) is None
