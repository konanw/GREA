import pytest

from grea.recovery.code.wasm.wasm_erased_receivers import rebind

EVIDENCE = dict(segmentSha256='a'*64, functionIndex=40, sha256='b'*64)
CHECK = dict(metadataMethodIndex=70, static=False, parameters=[dict(storage='enum')], result=dict(storage='bool'), evidence=EVIDENCE)
TARGETS = {40: CHECK, 41: dict(CHECK, static=True), 42: dict(CHECK, methodInfoParameter=False),
           43: dict(CHECK, result=dict(storage='struct', components=[1])), 44: dict(CHECK, invoker='virtual')}


def run(code, *, ignores=lambda *identity: identity == ('a'*64, 40, 'b'*64, 0)):
    def calls(key):
        if key[1] == 99:
            raise ValueError('unbound')
        return TARGETS.get(key[1])
    return rebind(code, 5, calls, ignores)


def site(call=40, *, between=((0x41, 123), (0x21, 0), (0x02,)), receiver=(0x41, 123), producer=(0x10, 30), tail=((0x41, 123),)):
    # g(); drop; ...; f(<word>, 205, <word>)
    return [(0x41, 9000), (0x28, 2, 0), producer, (0x1a,), *between, receiver, (0x41, 205), *tail, (0x10, call), (0x0d, 0), (0x0b,), (0x0b,)]


def test_dropped_value_becomes_the_receiver_of_the_call_that_ignores_it():
    code, added, proofs = run(site())
    assert added == 1 and code[3] == (0x21, 5) and code[7] == (0x20, 5)
    assert [r for n, r in enumerate(code) if n not in (3, 7)] == [r for n, r in enumerate(site()) if n not in (3, 7)]
    assert proofs == [dict(kind='erased-receiver-rebound', metadataMethodIndex=70, discardedWord=123, source=EVIDENCE)]
    # Each site gets its own local; a callee without the trailing MethodInfo word has one operand less.
    twice, added, proofs = run(site()[:-1] + site())
    assert added == 2 and [r for r in twice if r in ((0x21, 5), (0x21, 6), (0x20, 5), (0x20, 6))] == [(0x21, 5), (0x20, 5), (0x21, 6), (0x20, 6)]
    code, added, _ = run(site(42, tail=()))
    assert added == 1 and code[7] == (0x20, 5)
    code, added, _ = run(site(producer=(0x11, 3, 0)))
    assert added == 1


@pytest.mark.parametrize('code,options', [
    (site(41), {}),                                             # a static callee has no receiver
    (site(43), {}),                                             # hidden return buffer: another operand layout
    (site(44), {}),                                             # an invoker takes its receiver elsewhere
    (site(99), {}),                                             # unbound callee
    (site(45), {}),                                             # unknown callee
    (site(), dict(ignores=lambda *identity: False)),            # the callee reads its receiver
    (site(receiver=(0x20, 3)), {}),                             # the receiver is a real value
    (site(between=((0x41, 1), (0x21, 0), (0x20, 0), (0x28, 2, 8), (0x1a,))), {}),   # a read between the drop and the call
    (site(between=((0x20, 2), (0x21, 0))), {}),                 # a move of a non-constant
    (site(producer=(0x28, 2, 12)), {}),                         # the dropped value is not a call result
    (site(tail=((0x20, 1), (0x28, 2, 8))), {}),                 # an operand that is not a plain push
    (site(between=((0x03,),)), {}),                             # a loop header between them
])
def test_other_shapes_are_left_alone(code, options):
    assert run(code, **options) == (code, 0, [])
