import pytest
from grea.recovery.code.wasm.wasm_iterator_factory import recognize
from recovery.test_wasm_code_sources import uleb


def test_factory_requires_pinned_type_allocation_and_exact_capture_stores():
    # Positive source-only shape: guarded TypeInfo initialization, allocate,
    # initialize state/captured owner, return; no original module execution.
    binding=dict(initializer=dict(kind='direct',index=1,typeIndex=0),allocator=dict(kind='direct',index=2,typeIndex=0))
    raw=bytes.fromhex('0041102d000045044041201001411041013a00000b412028020010022101200141003602082001200036021020010f0b')
    usage=lambda a:dict(kind='type-info',type=dict(typeDefinitionIndex=7))
    describe=lambda ti:dict(state=dict(offset=8,target='state'),capture=dict(offset=16,target='capture'),nativeType='GreaSourceType7',constructorMethodIndex=19,typeIndex=7)
    row=recognize(raw,binding,usage,describe);assert row['source']=='return new GreaSourceType7(0) { @capture = this };'and row['dependenciesNotClaimedRestored']==[19]
    for wrong in [raw.replace(bytes.fromhex('1002'),bytes.fromhex('1003')),raw.replace(bytes.fromhex('360210'),bytes.fromhex('360214')),raw.replace(bytes.fromhex('2000360210'),bytes.fromhex('2001360210')),raw[:-1]+bytes.fromhex('41010b')]:
        with pytest.raises(ValueError):recognize(wrong,binding,usage,describe)
    with pytest.raises(ValueError):recognize(raw,binding,lambda _:dict(kind='method-info'),describe)
