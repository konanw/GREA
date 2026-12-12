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


def test_inlined_interface_lookup_needs_unchanged_receiver_and_exclusive_entry_pair():
    from grea.recovery.code.wasm.wasm_virtual_dispatch import INLINED_INTERFACE, inlined_interface_calls
    receiver, arg, pointer = (0x20,0), (0x20,1), (0x20,5)
    code = [receiver,(0x41,240),(0x28,2,0),(0x41,7),(0x10,80),(0x21,5),receiver,arg,
            pointer,(0x28,2,4),pointer,(0x28,2,0),(0x11,9,0),(0x0b,)]
    target = dict(metadataMethodIndex=10)
    def bind(fn, address, slot, signature, arity):
        assert (fn,address,slot,signature,arity)==(80,240,7,9,1)
        return target
    assert inlined_interface_calls(code,{240},bind) == ([receiver,arg,(INLINED_INTERFACE,0),(0x0b,)], [target])
    assert inlined_interface_calls(code,set(),bind) == (code,[])
    assert inlined_interface_calls(code,{240},lambda *args:None) == (code,[])
    for index, row in ((6,(0x20,2)), (7,(0x10,7)), (9,(0x28,2,8)), (12,(0x11,9,1))):
        other=list(code)
        other[index]=row
        assert inlined_interface_calls(other,{240},bind) == (other,[])
    other = code[:-1]+[pointer,(0x1a,),(0x0b,)]
    assert inlined_interface_calls(other,{240},bind) == (other,[])


def test_table_dispatched_interface_lookup_keeps_its_own_slot_and_type():
    from grea.recovery.code.wasm.wasm_virtual_dispatch import INLINED_INTERFACE, inlined_interface_calls
    obj, arg, data = (0x20, 4), (0x20, 1), (0x20, 5)
    head = [obj,(0x41,240),(0x28,2,0),(0x41,7)]
    tail = [(0x21,5),obj,arg,data,(0x28,2,4),data,(0x28,2,0),(0x11,9,0),(0x0b,)]
    def bind(lookup, address, slot, signature, argc):
        if (lookup,address,slot,signature,argc) == (('indirect',80,3),240,7,9,1):
            return dict(metadataMethodIndex=10)
    for target, call in [((0x41,80),(0x11,3,0)), ((0x41,81),(0x11,3,0)),
                         ((0x41,80),(0x11,9,0)), ((0x41,80),(0x11,3,1)), ((0x20,2),(0x11,3,0))]:
        code = [*head, target, call, *tail]
        result, declarations = inlined_interface_calls(code, {240}, bind)
        if target == (0x41,80) and call == (0x11,3,0):
            assert result == [obj,arg,(INLINED_INTERFACE,0),(0x0b,)] and declarations==[dict(metadataMethodIndex=10)]
        else:
            assert result == code and not declarations
