import hashlib

import pytest

from grea.recovery.code.wasm.source_signatures import return_spelling
from grea.recovery.code.wasm.wasm_method_variants import equivalent_implementations, guard_normal_form
from recovery.code.wasm.test_metadata_guard_positions import INIT, guard


def usage(address):
    return dict(kind='method-definition',metadataMethodIndex=address)


def compare(left, right, *, change_abi=False):
    entries, functions = {}, {}
    for n,body in enumerate((left,right)):
        abi = dict(params=[127],results=[126] if n and change_abi else [127])
        original = dict(functionIndex=20+n,offset=0,bytes=len(body),typeSignature=abi,sha256=hashlib.sha256(body).hexdigest())
        functions[30+n] = original,body,'same-module'
        entries[10+n,30+n,'same-module',20+n] = []
    return equivalent_implementations(entries,functions,lambda _:INIT,usage,{'same-module':dict(globals=[])})


def test_only_guard_cell_identity_can_vary():
    def body(flag, second=None, address=45, value=7, locals_=b'\x00'):
        return locals_+guard(flag,address)+guard(flag if second is None else second,46)+bytes([0x41,value,0x0f,0x0b])
    left = body(50)
    records = compare(left,body(51))
    assert [r['metadataGuardCells'] for r in records]==[[50],[51]]
    assert records[0]['sha256']!=records[1]['sha256']
    for different in (body(51,52),body(51,address=48),body(51,value=8),body(51,locals_=bytes([1,1,127]))):
        with pytest.raises(ValueError,match='different'):
            compare(left,different)
    with pytest.raises(ValueError,match='different'):
        compare(left,left,change_abi=True)
    with pytest.raises(ValueError,match='cell also used'):
        compare(body(50,value=50),body(51,value=51))


def test_global_spill_requires_the_import_and_its_immediate_call():
    body = bytes.fromhex('004101240323031100000b')
    with pytest.raises(ValueError,match='dispatch global'):
        guard_normal_form(body,None,usage)
    imports=[{}, {}, {}, dict(module='wasm_split',name='__wasm_split_waitTableId',type=127,mutable=1)]
    guard_normal_form(body,None,usage,imports)
    with pytest.raises(ValueError,match='dispatch global'):
        guard_normal_form(body.replace(bytes.fromhex('110000'),bytes.fromhex('1a')),None,usage,imports)


def test_split_variants_require_the_same_memory_table_and_original_helper():
    table = dict(module='host', name='functions', elementType=0x70)
    bindings = {s: dict(tables=[table], globals=[]) for s in ('main', 'split')}
    signature = dict(params=[127], results=[127])
    entries, functions = {}, {}
    for spec, module, call in [(1, 'main', '1002'), (2, 'split', '4109110100')]:
        raw = bytes.fromhex('002000'+call+'0b')
        source = dict(functionIndex=8, offset=0, bytes=len(raw), typeSignature=signature,
                      sha256=hashlib.sha256(raw).hexdigest())
        functions[spec] = source,raw,module
        entries[spec,spec,module,8] = []
    def compare(memory, *, wrong_target=False):
        def dispatch(module, key):
            assert (module,key) in [('main',('direct',2,0)), ('split',('indirect',9,1))]
            index = 3 if wrong_target and module == 'split' else 2
            return 'main',dict(functionIndex=index,sha256='a'*64,typeSignature=signature)
        return equivalent_implementations(entries,functions,lambda _:None,usage,bindings,
            dispatch=dispatch,types={'main':{},'split':{1:signature}},shared_memory=memory)
    same = {'main','split'}
    proofs = compare(same)
    assert [p['originalCalls'][0]['kind'] for p in proofs] == ['direct','indirect']
    assert all(p['originalCalls'][0]['functionIndex']==2 for p in proofs)
    with pytest.raises(ValueError,match='different'):
        compare(same, wrong_target=True)
    with pytest.raises(ValueError,match='memory'):
        compare({'main'})
    bindings['split'] = dict(tables=[dict(table,name='alternate')], globals=[])
    with pytest.raises(ValueError,match='table'):
        compare(same)


def test_split_frame_compares_reviewed_invokes_by_registered_context():
    abi = dict(params=[], results=[])
    table = dict(module='primary', name='table', elementType=0x70)
    stack = dict(module='primary', name='global$0', type=127, mutable=1)
    bindings = {module: dict(tables=[table], globals=[stack]) for module in ('a', 'b')}
    imports = {module: {i: dict(module='env', name='invoke_v', signature=dict(params=[127], results=[]))}
               for module, i in (('a', 3), ('b', 4))}
    entries = {}
    functions = {}
    for i, module in enumerate(imports):
        # Save a scratch frame, call invoke_v, then read and clear its flag.
        raw = (bytes.fromhex('01027f230041106b22002400410c410036020041')
               + bytes([30+i, 0x10, 3+i])
               + bytes.fromhex('410c2802002101410c4100360200200041106a24000b'))
        source = dict(functionIndex=10+i, offset=0, bytes=len(raw), typeSignature=abi,
                      sha256=hashlib.sha256(raw).hexdigest())
        entries[i, i, module, 10+i] = []
        functions[i] = source, raw, module
    exceptions = {module: dict(threw=12, roles={}, invokes={i: abi}, signature=lambda _: None)
                  for module, i in (('a', 3), ('b', 4))}

    def compare(context, *, wrong_abi=False):
        def dispatch(module, key):
            if key[0] == 'direct':
                return module, None
            kind, slot, signature = key
            assert (kind, signature) == ('invoke', abi)
            return 'a', dict(functionIndex=slot, sha256=str(slot), typeSignature=dict(params=[127], results=[])
                             if wrong_abi and module=='b' else signature)

        return equivalent_implementations(entries, functions, lambda _: None, usage, bindings,
            dispatch=dispatch, types={'a': {}, 'b': {}}, shared_memory=set(bindings), exceptions=exceptions,
            imports=imports, context_dispatch=context)

    def match(spec, signature, site, frame, segment, body):
        assert signature == abi and segment == 'a' and frame['size'] == 16
        assert site['slot'] == (0x41, 30+spec) and body['functionIndex'] == 30+spec
        return dict(contextMethodSpecIndex=8, metadataMethodIndex=7)

    proofs = compare(match)
    assert [r['originalCalls'][0]['index'] for r in proofs] == [30, 31]
    with pytest.raises(ValueError, match='different instructions'):
        compare(lambda *args: None)
    with pytest.raises(ValueError, match='invoke ABI'):
        compare(match, wrong_abi=True)
    bindings['b']['globals'] = [dict(stack, name='custom-global')]
    with pytest.raises(ValueError, match='private frame import'):
        compare(match)


def test_return_spelling_uses_each_declared_method_parameter():
    declaration='public static Dictionary<K, V> Map<K, V>(K key) { }'
    assert return_spelling(declaration,'Map',['K','V'])=='Dictionary<K, V>'
    with pytest.raises(ValueError,match='parameters'):
        return_spelling(declaration,'Map',['V','K'])
