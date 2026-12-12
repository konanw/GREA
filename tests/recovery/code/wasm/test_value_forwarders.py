"""A plain forwarder of by-value arguments is recognized by executing its copies byte for byte."""
import pytest

from grea.recovery.code.wasm.wasm_value_forwarders import forwarded_call

# Shapes taken from an optimized build: one 12-byte value in, one 16-byte value out, through an indirect slot.
VALUE = ('01017e230041206b2102200224002002200128020836020820022001280200ad2001280204ad42208684370300200241106a2002200241e1ed0a1105002002'
         '290318210320002003a736020820002003422088a736020c2002290310210320002003a736020020002003422088a7360204200241206a24000b')
# A 16-byte value in, a 12-byte value out.
REVERSE = ('01017e230041206b21022002240020022001280208ad200128020cad4220868437030820022001280200ad2001280204ad42208684370300200241106a'
           '2002200241e2ed0a110500200020022802183602082002290310210320002003a736020020002003422088a7360204200241206a24000b')


def body(text):
    return bytes.fromhex(text)


def test_value_argument_and_value_result_are_forwarded_unchanged():
    assert forwarded_call(body(VALUE), [12], 16, False) == ('indirect', 177889, 5)
    assert forwarded_call(body(REVERSE), [16], 12, False) == ('indirect', 177890, 5)


def test_scalar_forwarders():
    # (a, b, methodInfo) -> call 7 (a, b, 0)
    assert forwarded_call(body('0020002001410010070b'), [None, None], None, True) == ('direct', 7, 0)
    # The incoming pointer of a value argument may be handed on as it is.
    assert forwarded_call(body('002000410010070b'), [8], None, True) == ('direct', 7, 0)
    assert forwarded_call(body('002000410010070b'), [None], None, False) == ('direct', 7, 0)


@pytest.mark.parametrize('change,reason', [
    (lambda text: text.replace('2001280208360208', '2001280200360208', 1), 'an argument byte comes from another offset'),
    (lambda text: text.replace('200128020836020820', '410736020820', 1), 'an argument word is replaced by a constant'),
    (lambda text: text.replace('20002003a7360208', '20002003a7360200', 1), 'a result byte lands at another offset'),
    (lambda text: text.replace('20002003422088a7360204', '', 1), 'the result is copied only in part'),
    (lambda text: text.replace('200241206a2400', '', 1), 'the frame is not released'),
])
def test_anything_but_an_exact_copy_is_refused(change, reason):
    changed = change(VALUE)
    assert changed != VALUE, reason
    assert forwarded_call(body(changed), [12], 16, False) is None, reason


def test_sizes_and_shapes_have_to_match_the_signature():
    assert forwarded_call(body(VALUE), [16], 16, False) is None      # the callee would read four uncopied bytes
    assert forwarded_call(body(VALUE), [12], 12, False) is None      # four bytes would land outside the caller's buffer
    assert forwarded_call(body(VALUE), [12], 20, False) is None      # four result bytes never reach the caller
    assert forwarded_call(body(VALUE), [12, None], 16, False) is None
    # Two calls, a branch, or a scalar that is changed on the way.
    assert forwarded_call(body('002000410010072000410010070b'), [None], None, False) is None
    assert forwarded_call(body('00200004400b2000410010070b'), [None], None, False) is None
    assert forwarded_call(body('00200041016a410010070b'), [None], None, True) is None
    assert forwarded_call(body('0020004100100741016a0b'), [None], None, True) is None
