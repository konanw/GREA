import pytest

from grea.recovery.code.wasm.wasm_slot_choices import expand
from grea.recovery.code.wasm.wasm_state_ir import local_webs

INVOKERS = {9: dict(kind='virtual', arguments=[], results=[], structReturn=False, evidence={}),
            10: dict(kind='virtual', arguments=[0x7f], results=[], structReturn=False, evidence={}),
            11: dict(kind='virtual', arguments=[], results=[0x7f], structReturn=False, evidence={}),
            12: dict(kind='interface', arguments=[0x7f], results=[], structReturn=False, evidence={})}


def run(code):
    return expand(code, lambda key: INVOKERS.get(key[1]), local_webs)


def choose(first=13, second=14, *, call=(0x10, 9), operands=((0x20, 0),), tail=()):
    # slot = cond ? first : second; invoke(slot, this, ...)
    return [(0x20, 1), (0x04,), (0x41, first), (0x21, 2), (0x05,), (0x41, second), (0x21, 2), (0x0b,),
            (0x20, 2), *operands, call, *tail, (0x0b,)]


def test_merged_constant_slot_becomes_one_call_per_slot():
    code, proofs = run(choose())
    assert code[8:] == [(0x20, 2), (0x41, 13), (0x46,), (0x04,), (0x41, 13), (0x20, 0), (0x10, 9), (0x05,),
                        (0x41, 14), (0x20, 0), (0x10, 9), (0x0b,), (0x0b,)]
    assert proofs == [dict(kind='virtual-slot-choice', local=2, slots=[13, 14], invokerFunctionIndex=9)]
    # Arguments travel with each case; the writes of the slot local stay.
    code, _ = run(choose(call=(0x10, 10), operands=((0x20, 0), (0x41, 7))))
    assert code[:8] == choose()[:8]
    assert code[12:16] == [(0x41, 13), (0x20, 0), (0x41, 7), (0x10, 10)] and code[17:20] == [(0x41, 14), (0x20, 0), (0x41, 7)]


def test_three_slots_nest_and_keep_the_last_case_unconditional():
    chain = [(0x20, 1), (0x04,), (0x41, 3), (0x21, 2), (0x05,), (0x20, 0), (0x04,), (0x41, 5), (0x21, 2), (0x05,),
             (0x41, 4), (0x21, 2), (0x0b,), (0x0b,), (0x20, 2), (0x20, 0), (0x10, 9), (0x0b,)]
    code, proofs = run(chain)
    assert proofs[0]['slots'] == [3, 4, 5]
    assert code[14:] == [(0x20, 2), (0x41, 3), (0x46,), (0x04,), (0x41, 3), (0x20, 0), (0x10, 9), (0x05,),
                         (0x20, 2), (0x41, 4), (0x46,), (0x04,), (0x41, 4), (0x20, 0), (0x10, 9), (0x05,),
                         (0x41, 5), (0x20, 0), (0x10, 9), (0x0b,), (0x0b,), (0x0b,)]


@pytest.mark.parametrize('code', [
    choose(call=(0x10, 11), tail=((0x1a,),)),                         # the invoker returns a value
    choose(call=(0x10, 12), operands=((0x20, 0), (0x41, 7))),         # an interface invoker
    choose(call=(0x10, 20)),                                          # not an invoker
    choose(13, 13),                                                   # one constant: nothing to choose
    choose(operands=((0x20, 0), (0x28, 2, 8))),                       # an operand that is not a plain push
    [(0x20, 2), (0x20, 0), (0x10, 9), (0x0b,)],                       # the slot is the entry value of the local
    [(0x20, 1), (0x04,), (0x41, 13), (0x21, 2), (0x05,), (0x20, 0), (0x28, 2, 8), (0x21, 2), (0x0b,),
     (0x20, 2), (0x20, 0), (0x10, 9), (0x0b,)],                       # one path computes the slot
    [(0x41, 13), (0x20, 0), (0x10, 9), (0x0b,)],                      # already a constant slot
])
def test_any_other_slot_or_invoker_is_left_alone(code):
    assert run(code) == (code, [])
