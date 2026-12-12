import pytest

from grea.recovery.code.wasm.wasm_state_ir import lower


INTEGER = dict(identity='int',storage='int',type='int')
REFERENCE = dict(identity='18:1',storage='reference',type='Example.Item',typeDefinitionIndex=1)


@pytest.mark.parametrize('initial',[b'\x41\x00\x21\x00',b'\x41\x01\x21\x00',b''])
def test_loop_select_retypes_a_zero_initialized_reused_parameter(initial):
    # Local 0 is originally an integer parameter. The initial store severs
    # that reaching definition before select feeds its own result back.
    body = b'\0'+initial+bytes.fromhex('024003402000200120021b21004100210220020d000b0b20000f0b')
    parameters = [dict(INTEGER,name='word'),dict(REFERENCE,name='item'),dict(INTEGER,name='flag')]
    def recover():
        return lower(body,{},parameters,REFERENCE,static=True,object_abi=True,force_definition_webs=True)
    if initial == b'\x41\x00\x21\x00':
        source = recover()['source']
        assert 'Example.Item greaVar0' in source and ' = null;' in source and ' ? ' in source
        assert '@word' not in source
    else:
        with pytest.raises(ValueError):
            recover()


@pytest.mark.parametrize('other_arm',[0,1])
def test_reference_return_retypes_only_a_proven_zero_web(other_arm):
    body = bytes.fromhex('0020010440410021000541')+bytes([other_arm])+bytes.fromhex('21000b20000f0b')
    parameters = [dict(INTEGER,name='word'),dict(INTEGER,name='flag')]
    def recover():
        return lower(body,{},parameters,REFERENCE,static=True,object_abi=True,force_definition_webs=True)
    if other_arm:
        with pytest.raises(ValueError):
            recover()
    else:
        source = recover()['source']
        assert 'Example.Item greaVar0' in source and source.count(' = null;') >= 2
        assert '@word' not in source
