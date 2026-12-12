import hashlib
import json
from pathlib import Path
import struct

import pytest

from grea.recovery.code.wasm.method_fragments import prepare
from grea.recovery.code.wasm.wasm_generic_interface import recognize
from grea.recovery.code.wasm.wasm_code_sources import _u32
from recovery.code.wasm.test_state_fragments import fixture
from recovery.test_wasm_code_sources import section, uleb


@pytest.mark.parametrize('mode', ['unique', 'other-table', 'other-abi', 'ambiguous', 'managed-twin'])
def test_internal_call_binds_by_shared_table_and_unique_raw_methoddef(tmp_path, mode):
    spec, args = fixture(tmp_path)

    def pin(name, data):
        (tmp_path / name).write_bytes(data)
        return dict(path=name, sha256=hashlib.sha256(data).hexdigest())

    raw = bytearray((tmp_path / 'metadata').read_bytes().replace(
        b'set_Value\0', b'WriteData\0').replace(b'.ctor\0', b'Run__\0').replace(b'get_Value\0', b'AlsoWrite\0'))
    methods, _ = struct.unpack_from('<II', raw, 8 + 5 * 8)
    struct.pack_into('<HH', raw, methods + 32 + 24, 0x16, 0x1000)
    twin = mode == 'managed-twin'
    if mode == 'ambiguous' or twin:
        # A second static method with the same signature: another InternalCall declaration, or a managed
        # method whose whole body is the same call and that the optimizer merged with the stub.
        struct.pack_into('<i', raw, methods + 8, 2)
        struct.pack_into('<HHHH', raw, methods + 24, 0x16, 0 if twin else 0x1000, 65535, 1)
    spec['metadata'] = pin('metadata', raw)
    dump = (tmp_path / 'dump').read_text().replace('set_Value', 'WriteData').replace('.ctor', 'Run__')
    dump = dump.replace('public void WriteData', 'public static void WriteData')
    getter = 'public static void AlsoWrite(object value)' if mode == 'ambiguous' or twin else 'public object AlsoWrite()'
    spec['dump'] = pin('dump', dump.replace('public object get_Value()', getter).encode())

    original = (tmp_path / 'module').read_bytes()
    header = original[:8]
    support = {}
    cursor = 8
    while cursor < len(original):
        tag = original[cursor]
        size, start = _u32(original, cursor + 1, len(original))
        cursor = start + size
        if tag in (5, 11):
            support[tag] = section(tag, original[start:cursor])

    def imports(name):
        return section(2, b'\1\3env' + uleb(len(name)) + name + b'\x01\x70\0\x09')

    def bodies(*ops):
        code = tuple(bytes.fromhex(body) for body in ops)
        return section(10, uleb(len(code)) + b''.join(uleb(len(b)) + b for b in code))

    sigs = bytes.fromhex('0460027f7f017f 60027f7f00 60017f00 60017e00')
    native_type = 3 if mode == 'other-abi' else 2
    constant = '4200' if native_type == 3 else '4100'
    elements = '0041020b0101 0041080b0102'
    if mode != 'ambiguous' and not twin:
        elements = '0041000b0100 ' + elements
    primary = (header + section(1,sigs) + imports(b'table') + section(3,bytes([3,0,1,native_type])) +
               support[5] + section(9,bytes([2 if mode == 'ambiguous' or twin else 3])+bytes.fromhex(elements)) +
               bodies('0020002802080b', '00'+constant+'10020b', '0020001a0b') + support[11])
    wrapper = '00200041081102000b'
    ambiguous = mode == 'ambiguous'
    secondary = (header + section(1,sigs) + imports(b'other' if mode=='other-table' else b'table') +
                 section(3,b'\2\1\1' if ambiguous else b'\1\1') +
                 section(9,bytes.fromhex('010041000b020001' if ambiguous else '010041000b020000' if twin else '010041010b0100')) +
                 (bodies(wrapper,wrapper) if ambiguous else bodies(wrapper)))
    spec.update(segments=[pin('module',primary),pin('other',secondary)],methods=[2])
    report = json.loads(Path(prepare(args())['report']).read_text())
    if mode == 'unique' or twin:
        method, = report['methods']
        call, = [op for op in method['stateIR']['operations'] if op['kind']=='call']
        native = call['source']['internalCallForwarder']
        assert method['source']=='Example.Node.@WriteData(null);'
        assert call['metadataMethodIndex']==1 and call['source']['token']=='0x06000002'
        assert native['tableSlot']==8 and native['functionIndex']==2
        assert native['segmentSha256']==spec['segments'][0]['sha256']
        assert native['signature']==dict(params=[127],results=[])
    else:
        assert not report['methods'] and len(report['blockedMethods'])==1
        if ambiguous:
            assert 'multiple source InternalCall forwarders' in json.dumps(report['blockedMethods'])


def test_generic_interface_requires_ordered_operands_inflated_methodinfo_and_inner_type():
    # Inputs: requested MethodInfo, receiver, i64, i32. The inner call takes
    # the receiver and both source arguments before the inflated MethodInfo.
    body = bytes.fromhex(
        '01017f 230041106b210420042400 2001200028021020002f012c1001280204'
        '2000200441086a1002 200120022003 200428020c200428020824032303110700'
        '2100200441106a240020000f0b')
    lookup = bytes.fromhex(
        '01057f 2000280200210420041008 20042f01b2012105 0240034020032106'
        '20032005460d01200341016a2103 20042802582107'
        '200720064103746a2802002001470d000b'
        '2004200720064103746a28020420026a4103746a41bc016a0f0b 41000b')
    writer = bytes.fromhex(
        '01037f 2000200110032100 2002200036020420022000280204360200'
        '200228020421002000210520002802202104 230041106b210320032400'
        '024002400240 20052802004504400c010b 200341106a24000c02 0b000b000b0b')
    inflate = bytes.fromhex(
        '01017f 20002d002f41027104402000280220210220022802002100200228020421020b'
        '20002002200128022028020810040f0b')
    instantiate = bytes.fromhex(
        '01017f 230041106b210320032400 200320023602082003200136020420032000360200'
        '2003410110052100200341106a240020000f0b')
    i32 = 0x7f
    three_words = dict(params=[i32]*3,results=[i32])
    two_words = dict(params=[i32]*2,results=[i32])
    functions = {1:(three_words,lookup), 2:(dict(params=[i32]*3,results=[]),writer),
                 3:(two_words,inflate),4:(three_words,instantiate),5:(two_words,b'\0\x41\0\x0b')}

    def function(index, signature):
        found = functions.get(index)
        return found[1] if found and found[0]==signature else None

    outer = dict(params=[i32,i32,0x7e,i32],results=[i32])
    inner = dict(params=[i32,0x7e,i32,i32],results=[i32])
    signatures = {7:inner}
    proof = recognize(body,outer,function,signatures.get)
    assert proof and proof['signature']==inner and proof['invocationDataOffset']==8
    assert proof['inflateFunction']==3 and proof['registrationLookupFunction']==5
    for old,new in [('200120022003','200120032002'),('28020c','280208'),('110700','110701')]:
        mutated = bytes.fromhex(body.hex().replace(old,new))
        assert mutated!=body
        assert recognize(mutated,outer,function,signatures.get) is None
    assert recognize(body,outer,function,{7:outer}.get) is None
    functions[3] = (two_words,bytes.fromhex(inflate.hex().replace('2001280220280208','2000280220280208')))
    assert recognize(body,outer,function,signatures.get) is None
