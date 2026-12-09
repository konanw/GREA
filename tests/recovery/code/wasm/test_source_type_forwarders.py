import pytest
from grea.recovery.code.wasm.source_type_forwarders import enum_shape


def test_only_same_explicit_original_enum_values_can_be_forwarded():
    a=b'namespace Game { public enum Level : byte { NONE=0, A=1, BOTH=3, } }'
    b=b'// previous declaration\nnamespace Game {public enum Level:byte {NONE=0,A=0x01,BOTH=3}}'
    assert enum_shape(a,'Game.Level')==enum_shape(b,'Game.Level')==('byte',{'NONE':0,'A':1,'BOTH':3})
    for bad in [a.replace(b'A=1',b'A=Other'),a.replace(b'A=1',b'NONE=1'),a.replace(b'byte',b'float'),a+b' class Extra {}']:
        with pytest.raises(ValueError):enum_shape(bad,'Game.Level')
