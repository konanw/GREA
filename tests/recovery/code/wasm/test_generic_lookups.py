import pytest

from grea.recovery.code.wasm.wasm_catch_regions import _disjoint_frame
from grea.recovery.code.wasm.wasm_generic_lookups import lookup_shape
from grea.recovery.code.wasm.wasm_state_ir import local_webs
from grea.recovery.code.wasm.wasm_exception_regions import EXCEPTION_REGION


def normalized(reference):
    fp = (0x20,3)
    slot, width = (12,4) if reference else (8,8)
    head = [(0x23,0),(0x41,16),(0x6b,),(0x21,3),fp,(0x24,0),
            (0x41,111),(0x2d,0,0),(0x45,),(0x04,),(0x41,222),(0x10,9),(0x41,333),(0x10,9),
            (0x41,111),(0x41,1),(0x3a,0,0),(0x0b,),fp]
    head += [(0x41,0),(0x36,2,slot)] if reference else [(0x42,0),(0x37,3,slot)]
    head += [(0x41,222),(0x28,2,0),(0x21,4),(0x02,),(0x20,0),(0x20,1)]
    cls = [(0x20,4),(0x28,2,16),(0x28,2,96),(0x28,2,12)]
    head += cls+cls+[(0x28,2,4),(0x24,3),(0x23,3),(0x11,5,0),(0x41,-1),(0x73,),(0x41,31),(0x76,),(0x04,),(0x02,)]
    regions = [dict(tableSlot=i,handler='jump') for i in (10,20,30)]
    def protected(n,args,abi,dest,exit):
        return [(EXCEPTION_REGION,n),(0x04,)]+args+[(0x41,regions[n]['tableSlot']),(0x11,abi,0),(0x21,dest)]+exit+[(0x0b,)]
    failed = [(0x05,),(0x0c,1)]
    head += protected(0,[(0x20,0),(0x20,1),(0x41,333),(0x28,2,0)],5,4,failed)
    head += [(0x20,2),(0x28,2,28),(0x21,0)] + protected(1,[(0x20,0),(0x41,2)],2,1,failed)
    head += protected(2,[(0x20,4),(0x20,1)],2,0,[(0x0c,3)])
    head += [(0x0b,),(0x0b,),fp,(0x41,slot),(0x6a,),(0x41,width),(0x10,19),fp]
    head += [(0x28,2,slot),(0x21,0),(0x0b,)] if reference else [(0x41,slot),(0x6a,),(0x21,0),(0x0b,),(0x20,0),(0x29,3,0),(0x21,5)]
    code = head+[fp,(0x41,16),(0x6a,),(0x24,0),(0x20,0 if reference else 5),(0x0f,),(0x0b,)]
    return [tuple(list(r)) for r in code], (127,127) if reference else (127,127,126), regions


@pytest.mark.parametrize('reference',[True,False])
def test_lookup_validates_the_two_returns_and_every_exception_edge(reference):
    code, locals_, regions = normalized(reference)
    def read(rows):
        return lookup_shape(rows,locals_,regions,dict(kind='direct',index=9,typeIndex=0),reference)
    result = read(code)
    assert (result['contains'],result['item'],result['entry'],result['classSlot'])==(222,333,12,2)
    assert result['width']==(4 if reference else 8)
    for old, new in [((0x0c,3),(0x0c,1)),((0x28,2,28),(0x28,2,24)),((0x41,-1),(0x41,0))]:
        with pytest.raises(ValueError):
            read([new if row==old else row for row in code])
    with pytest.raises(ValueError):
        read(code[:-1]+[(0x10,7),(0x0b,)])
    binding = dict(frame_zero=lambda fn,offset,width: fn==19 and offset+width==16)
    assert _disjoint_frame(code,3,{0,4},binding,local_webs)
    assert not _disjoint_frame(code,3,{4,12},binding,local_webs)
    assert not _disjoint_frame(code,3,{0,4},{},local_webs)
    assert not _disjoint_frame(code[:-1]+[(0x20,3),(0x10,100),(0x0b,)],3,{0,4},binding,local_webs)
