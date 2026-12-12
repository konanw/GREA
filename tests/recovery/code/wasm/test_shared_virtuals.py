import struct

import pytest

from grea.recovery.code.wasm.wasm_shared_virtuals import dispatch_slots


def test_closed_vtable_methodspec_selects_the_inherited_implementation_only():
    raw = bytearray(608)
    struct.pack_into('<II',raw,8+17*8,256,24)
    struct.pack_into('<II',raw,8+19*8,320,264)
    types = [dict(index=i) for i in range(3)]
    method = dict(index=15,slot=1,declaringType=0)
    for i,(kind,index) in enumerate(((3,15),(6,25),(3,16))):
        struct.pack_into('<i',raw,320+i*88+56,2*i)
        struct.pack_into('<H',raw,320+i*88+74,2)
        struct.pack_into('<I',raw,256+(2*i+1)*4,kind<<29|index<<1|1)
    assert dispatch_slots(raw,types,method,{25})==[dict(typeIndex=1,methodSpecIndex=25,virtualSlot=1)]
    with pytest.raises(ValueError,match='No closed virtual'):
        dispatch_slots(raw,types,method,{26})
    assert dispatch_slots(raw,types,method,{26},registered_owner=True)==[
        dict(typeIndex=0,metadataMethodIndex=15,virtualSlot=1)]
    with pytest.raises(ValueError,match='differs'):
        dispatch_slots(raw,types,dict(method,index=16),{26},registered_owner=True)
    with pytest.raises(ValueError,match='differs'):
        dispatch_slots(raw,types,dict(method,slot=0),{25})
    struct.pack_into('<i',raw,320+88+56,7)
    with pytest.raises(ValueError,match='outside'):
        dispatch_slots(raw,types,method,{25})
