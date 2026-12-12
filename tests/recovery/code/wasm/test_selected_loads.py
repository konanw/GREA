import pytest

from grea.recovery.code.wasm.wasm_selected_loads import distribute

LOAD = (0x28, 2, 0)
A, B, C = (0x41, 9000), (0x41, 9004), (0x41, 9008)
FLAG = [(0x20, 0), (0x41, 16), (0x71,)]
OTHER = [(0x20, 0), (0x41, 6), (0x71,), (0x45,)]


def test_load_of_a_selected_constant_address_moves_to_each_constant():
    code = [A, B, *FLAG, (0x1b,), LOAD, (0x0f,), (0x0b,)]
    assert distribute(code) == ([A, LOAD, B, LOAD, *FLAG, (0x1b,), (0x0f,), (0x0b,)], 1)
    # A select operand can be another select of constants; every condition stays where it was.
    nested = [(0x20, 1), (0x21, 2), A, B, *FLAG, (0x1b,), C, *OTHER, (0x1b,), LOAD, (0x0f,), (0x0b,)]
    assert distribute(nested) == ([(0x20, 1), (0x21, 2), A, LOAD, B, LOAD, *FLAG, (0x1b,), C, LOAD, *OTHER, (0x1b,), (0x0f,), (0x0b,)], 1)
    right = [A, B, C, *FLAG, (0x1b,), *OTHER, (0x1b,), LOAD, (0x0b,)]
    assert distribute(right) == ([A, LOAD, B, LOAD, C, LOAD, *FLAG, (0x1b,), *OTHER, (0x1b,), (0x0b,)], 1)
    twice = [A, B, *FLAG, (0x1b,), LOAD, (0x1a,), B, C, *OTHER, (0x1b,), LOAD, (0x0b,)]
    out, count = distribute(twice)
    assert count == 2 and out.count(LOAD) == 4 and out[-2] == (0x1b,)


@pytest.mark.parametrize('code', [
    [A, (0x20, 3), *FLAG, (0x1b,), LOAD, (0x0b,)],                    # one operand is not a constant address
    [A, B, (0x20, 0), (0x10, 7), (0x1b,), LOAD, (0x0b,)],             # the condition has a call
    [A, B, *FLAG, (0x1b,), (0x41, 4), (0x6a,), LOAD, (0x0b,)],        # the selected address is adjusted first
    [A, LOAD, (0x0b,)],                                               # no select
    [A, B, *FLAG, (0x1b,), (0x21, 2), (0x0b,)],                       # the selection is not loaded here
    [(0x1b,), LOAD, (0x0b,)],                                         # operands outside the rows
])
def test_any_other_address_is_left_alone(code):
    assert distribute(code) == (code, 0)
