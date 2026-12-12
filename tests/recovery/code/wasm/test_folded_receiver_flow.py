import struct

import pytest

from grea.recovery.code.wasm.state_fragment_calls import CallMethods
from grea.recovery.code.wasm.wasm_state_ir import lower


INT = dict(identity='int', storage='int', type='int')
BASE = dict(identity='18:0', storage='reference', type='IValue', typeDefinitionIndex=0)
REFS = [dict(BASE, identity='18:'+str(ti), type=name, typeDefinitionIndex=ti, name=name.lower())
        for ti, name in enumerate(('Alpha', 'Beta'), 1)]


def choices():
    return [dict(metadataMethodIndex=n, owner=ref['type'], name='Read',
                 receiverTypeIndex=ref['typeDefinitionIndex'], receiverIdentity=ref['identity'],
                 static=False, parameters=[], result=INT, virtual=True, sealedDispatch=True,
                 methodInfoUnused=True, evidence=dict(segmentSha256='segment', functionIndex=8, sha256='body', slot=n+10))
            for n, ref in enumerate(REFS)]


class Metadata(CallMethods):
    def __init__(self):
        cases = choices()
        self.targets = {(n, n+10): c for n, c in enumerate(cases)}
        self.md = dict(
            types=[dict(flags=0x21, genericContainerIndex=-1, declaringIl2CppTypeIndex=-1),
                   *[dict(flags=1, genericContainerIndex=-1, declaringIl2CppTypeIndex=-1) for _ in cases]],
            methods=[dict(index=n, declaringType=c['receiverTypeIndex'], name='Read', slot=0, flags=0x1e6)
                     for n, c in enumerate(cases)],
        )
        self.raw = bytearray(176 + 3*88)
        struct.pack_into('<II', self.raw, 8+17*8, 168, 8)
        struct.pack_into('<II', self.raw, 8+19*8, 176, 3*88)
        for n, c in enumerate(cases):
            at = 176 + c['receiverTypeIndex']*88
            struct.pack_into('<i', self.raw, at+56, n)
            struct.pack_into('<H', self.raw, at+74, 1)
            struct.pack_into('<I', self.raw, 168+4*n, (3 << 29) | (n << 1) | 1)
        self.modules = {'segment': {8: dict(functionIndex=8, sha256='body',
                                           typeSignature=dict(params=[127, 127], results=[127]))}}

    def source_call(self, owner, module, key, object_abi, choice):
        return self.targets[choice]

    def value_type_definition(self, ti):
        return False

    def receiver_compatible(self, ti, merged):
        return ti == merged or (ti, merged) in ((1, 0), (2, 0))


def lift(metadata, *, guard='200445044041000f0b', reassignment='', other=None):
    # Two predecessors store different typed references in local 4. Their
    # common declaration is the interface. Only a reaching zero test allows
    # introducing managed calls on those concrete types.
    source = '01017f 20020440 20002104 05 20012104 0b '+guard+reassignment+' 2004410010080b'
    key = ('direct', 8, 0)
    target = metadata.with_reaching_receiver_binding(dict(foldedCandidates=list(metadata.targets.values())),
                                                      0, 'segment', key, list(metadata.targets))
    return lower(bytes.fromhex(source), {}, [REFS[0], other or REFS[1], dict(INT, name='pick')], INT,
                 static=True, object_abi=True, calls={key: target}, receiver_compatible=metadata.receiver_compatible,
                 common_reference=lambda *_: BASE, force_definition_webs=True)


def test_checked_merged_receiver_calls_the_same_body_through_each_fixed_declaration(tmp_path):
    from recovery.code.wasm.test_erased_receiver import run_managed

    metadata = Metadata()
    result = lift(metadata)
    assert 'is global::Alpha ?' in result['source']
    assert result['source'].count('.@Read()') == 2
    assert result['dependenciesNotClaimedRestored'] == [0, 1]
    proof, = [op for op in result['stateIR']['operations'] if op['kind'] == 'folded-reaching-receiver-call']
    assert [c['receiverTypeIndex'] for c in proof['declarations']] == [1, 2]
    run_managed(tmp_path, '''
interface IValue { int Read(); }
class Alpha : IValue { public int Read() => 11; }
class Beta : IValue { public int Read() => 22; }
class Derived : Alpha, IValue { public new int Read() => 99; }
class Probe {
    static int Read(Alpha alpha, Beta beta, int pick) { BODY }
    static int Main() => Read(new Derived(), null, 1) == 11
        && Read(null, new Beta(), 0) == 22 && Read(null, null, 0) == 0 ? 0 : 1;
}'''.replace('BODY', result['source']))


@pytest.mark.parametrize('guard,reassignment', [
    ('', ''),
    ('2004044000 0b', ''),
    ('200445044041000f0b', '20020440200021040b'),
])
def test_each_reaching_reference_requires_a_nonnull_check(guard, reassignment):
    with pytest.raises(ValueError, match='types admit'):
        lift(Metadata(), guard=guard, reassignment=reassignment)


@pytest.mark.parametrize('missing', ['body', 'final', 'vtable', 'method-info', 'origin'])
def test_merged_receiver_requires_each_fixed_method_and_physical_identity(missing):
    metadata = Metadata()
    other = None
    if missing == 'body':
        metadata.targets[1,11]['evidence']['sha256'] = 'different'
    elif missing == 'final':
        metadata.md['methods'][1]['flags'] &= ~0x20
    elif missing == 'vtable':
        struct.pack_into('<I', metadata.raw, 172, (3<<29)|1)
    elif missing == 'method-info':
        metadata.targets[1,11]['methodInfoUnused'] = False
    else:
        other = dict(BASE, name='other')
    with pytest.raises(ValueError, match='types admit'):
        lift(metadata, other=other)


def test_overlapping_reaching_classes_are_not_separate_dispatch_arms():
    metadata = Metadata()
    metadata.receiver_compatible = lambda ti, merged: ti == merged or merged == 0 or (ti, merged) == (2, 1)
    assert metadata.bind_reaching_receivers(0, 'segment', ('direct', 8, 0), (1, 2), 0,
                                           list(metadata.targets)) is None


def test_checked_local_reads_require_every_path_even_for_reused_nodes():
    from grea.recovery.code.wasm.wasm_call_receiver_flow import checked_local_reads

    reused_read = tuple([0x20, 0])
    checked = tuple([0x20, 0])
    tree = [(0x02, [(0x20, 0), (0x45,), (0x0d, 0), reused_read, checked], []), reused_read]
    assert checked_local_reads(tree) == {id(checked)}
