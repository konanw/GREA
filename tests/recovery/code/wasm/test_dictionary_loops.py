import pytest

from grea.recovery.code.wasm.wasm_dictionary_loops import CONTEXT, Shape, program, read_word, word


def test_context_call_binds_the_same_entry_and_indirect_type():
    address = [*CONTEXT, word(-64), (0x6B,), read_word(0)]
    identical = Shape([*address, *CONTEXT, read_word(64), read_word(4), (0x11, 7, 0)])
    assert identical.method('key', [127] * 3, [126], adjusted=True) == 16
    assert dict(identical.calls) == {'key': [(7, dict(params=[127]*3, results=[126]))]}

    wrong = Shape([*address, *CONTEXT, read_word(60), read_word(4), (0x11, 7, 0)])
    with pytest.raises(ValueError, match='different entries'):
        wrong.method('key', [127] * 3, [126], adjusted=True)
    other_table = Shape([*address, *address, read_word(4), (0x11, 7, 1)])
    with pytest.raises(ValueError, match='Unexpected context table'):
        other_table.method('key', [127] * 3, [126], adjusted=True)


@pytest.mark.parametrize('local,kind,store,match', [
    (2,8,(0x36,2,12),'overwrites a managed argument'),
    (3,8,(0x36,2,14),'aligned private frame'),
    (3,5,(0x3A,0,16),'aligned private frame'),
    (3,28,(0x36,2,12),'Unknown source dictionary key representation'),
])
def test_collection_key_must_fit_its_own_stack_cell(local,kind,store,match):
    code = [(0x20,local),word(0),store]
    with pytest.raises(ValueError, match=match):
        program(code,dict(local=local,size=16),kind,[127])
