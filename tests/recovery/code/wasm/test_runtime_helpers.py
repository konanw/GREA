import pytest
from grea.recovery.code.wasm.wasm_runtime_helpers import unbox, virtual_lookup

I32 = 0x7F
NULL_CHECK = bytes.fromhex('00' + '2000' + '0440' + '0f' + '0b' + '1007' + '00' + '0b')
UNBOX = bytes.fromhex('00' + '2000' + '1005' + '2000' + '280200' + '280220' + '2001' + '280220' + '46' + '0440'
                      + '2000' + '4108' + '6a' + '0f' + '0b' + '2000' + '2001' + '1006' + '00' + '0b')
LOOKUP = bytes.fromhex('01017f' + '2000' + '0440' + '2000' + '280200' + '2102' + '0240' + '2002' + '2d00bb01' + '4120' + '71' + '0440'
                       + '2002' + '2001' + '4103' + '74' + '6a' + '41bc01' + '6a' + '2100' + '0c01' + '0b'
                       + '2001' + '2000' + '1008' + '2100' + '0b' + '2000' + '280204' + '0f' + '0b' + '1009' + '00' + '0b')
SLOW = bytes.fromhex('00' + '2001' + '280200' + '100a' + '2001' + '280200' + '2000' + '4103' + '74' + '6a' + '41bc01' + '6a' + '0f' + '0b')
FUNCTIONS = {5: (dict(params=[I32], results=[]), NULL_CHECK), 6: (dict(params=[I32, I32], results=[]), b''),
             8: (dict(params=[I32, I32], results=[I32]), SLOW), 9: (dict(params=[], results=[]), b'')}


def test_unbox_helper_is_recognised_by_its_exact_body():
    assert unbox(UNBOX, FUNCTIONS.get) == dict(nullCheck=5, nullThrow=7, failureFunction=6, valueOffset=8)
    # Comparing the classes themselves, or returning the object, is another helper.
    for old, new in (('280220', '280224'), ('4108', '4100'), ('46', '47')):
        with pytest.raises(ValueError):
            unbox(bytes.fromhex(UNBOX.hex().replace(old, new)), FUNCTIONS.get)
    # The callees are part of the proof.
    with pytest.raises(ValueError, match='callee signature differs'):
        unbox(UNBOX, {**FUNCTIONS, 6: (dict(params=[I32], results=[]), b'')}.get)
    with pytest.raises(ValueError):
        unbox(UNBOX, {**FUNCTIONS, 5: (dict(params=[I32], results=[]), bytes.fromhex('00' + '0b'))}.get)
    with pytest.raises(ValueError, match='callee signature differs'):
        unbox(UNBOX, {}.get)


def test_virtual_lookup_helper_is_recognised_by_its_exact_body():
    assert virtual_lookup(LOOKUP, FUNCTIONS.get) == dict(slowLookup=8, nullThrow=9, vtableOffset=188, methodOffset=4)
    # Another table offset, the method pointer instead of the MethodInfo, or a different slow path.
    for old, new in (('41bc01', '41c001'), ('280204', '280200'), ('4103', '4102')):
        with pytest.raises(ValueError):
            virtual_lookup(bytes.fromhex(LOOKUP.hex().replace(old, new, 1)), FUNCTIONS.get)
    with pytest.raises(ValueError):
        virtual_lookup(LOOKUP, {**FUNCTIONS, 8: (dict(params=[I32, I32], results=[I32]), bytes.fromhex(SLOW.hex().replace('41bc01', '41c001')))}.get)
    with pytest.raises(ValueError):
        virtual_lookup(UNBOX, FUNCTIONS.get)


@pytest.mark.parametrize('ending', ['0b', '0f 0b'])
def test_runtime_forwarder_requires_the_entire_original_call_in_parameter_order(ending):
    from grea.recovery.code.wasm.wasm_runtime_helpers import passthrough_target

    signature = dict(params=[0x7f, 0x7f], results=[0x7f])
    def target(code):
        return passthrough_target(bytes.fromhex('00 '+code+' '+ending), signature)

    assert target('2000 2001 100c') == 12
    assert target('2001 2000 100c') is None
    assert target('2000 2001 0f 100c') is None
    assert target('2000 2001 100c 100d') is None
    assert target('2000 2001 100c 4100 2400') is None


@pytest.mark.parametrize('single', [True, False])
@pytest.mark.parametrize('mask', [None, 0xff, 0xffff])
def test_guarded_scalar_conversion_matches_native_wasm_at_boundaries(tmp_path, single, mask):
    import json
    import random
    import shutil
    import struct
    import subprocess

    from grea.recovery.code.wasm.wasm_runtime_helpers import guarded_float_to_word
    from grea.recovery.code.wasm.wasm_state_ir import lower
    from recovery.code.wasm.test_erased_receiver import run_managed
    from recovery.code.wasm.test_wasm_state_ir import INT
    from recovery.test_wasm_code_sources import uleb

    wasm_type, name, fmt = (0x7d, 'float', '<f') if single else (0x7c, 'double', '<d')
    const, less, ge, absolute, signed, unsigned = ((0x43,0x5d,0x60,0x8b,0xa8,0xa9) if single
                                                   else (0x44,0x63,0x66,0x99,0xaa,0xab))
    zero, signed_limit, unsigned_limit = (bytes([const])+struct.pack(fmt, v) for v in (0, 2**31, 2**32))
    get = bytes.fromhex('2000')
    # Locals in this control use a different numbering from the standard output of the compiler.
    body = (bytes.fromhex('01037f 0240')+get+unsigned_limit+bytes([less])+get+zero+bytes([ge,0x71,0x04,0x40])+
            get+bytes([unsigned])+bytes.fromhex('2103 0c01 0b 4100 2103 0b')+get+zero+bytes([less])+
            bytes.fromhex('2102 0240')+get+bytes([absolute])+signed_limit+bytes([less,0x04,0x40])+get+
            bytes([signed])+bytes.fromhex('2101 0c01 0b 418080808078 2101 0b 2001 2003 2002 1b 0f 0b'))
    projection = {}
    if mask is not None:
        projection = dict(resultMask=mask)
        body = body[:-2] + b'\x41' + uleb(mask) + b'\x71' + body[-2:]
    signature = dict(params=[wasm_type], results=[0x7f])
    assert guarded_float_to_word(body, signature) == dict(sourceType=name, **projection)
    assert not guarded_float_to_word(body.replace(unsigned_limit, signed_limit, 1), signature)
    assert not guarded_float_to_word(body.replace(bytes.fromhex('2003 2002 1b'), bytes.fromhex('2001 2002 1b')), signature)
    assert not guarded_float_to_word(body, dict(params=[wasm_type], results=[0x7e]))
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required to execute the native WASM control')
    def section(tag, contents):
        assert len(contents) < 128
        return bytes([tag, len(contents)]) + contents
    module = (b'\0asm\x01\0\0\0' + section(1, bytes([1,0x60,1,wasm_type,1,0x7f])) +
              section(3,b'\1\0') + section(7,b'\1\3run\0\0') + section(10,bytes([1,len(body)])+body))
    width = struct.calcsize(fmt)
    samples = [struct.pack(fmt, v) for v in (0, -0.0, -1.9, 1.9, -2**31, 2**31, 2**32,
               2**32-512, -2**31-256, float('nan'), float('inf'), -float('inf'))]
    rng = random.Random(5678)
    samples.extend(rng.randbytes(width) for _ in range(64))
    (tmp_path/'control.wasm').write_bytes(module)
    script = """const fs=require('node:fs');
const f=new WebAssembly.Instance(new WebAssembly.Module(fs.readFileSync(process.argv[1]))).exports.run;
const values=JSON.parse(fs.readFileSync(0,'utf8'));
process.stdout.write(JSON.stringify(values.map(x=>f(Buffer.from(x,'hex')[process.argv[2]]()))));"""
    raw = subprocess.check_output([node, '-e', script, tmp_path/'control.wasm', 'readFloatLE' if single else 'readDoubleLE'],
                                  input=json.dumps([s.hex() for s in samples]).encode())
    expected = json.loads(raw)
    desc = dict(name='value', type=name, storage=name, identity=name)
    check = dict(kind='guarded-float-to-word', sourceType=name, sourceHelper=dict(functionIndex=7), **projection)
    result = lower(bytes.fromhex('00 2000 1007 0f 0b'), {}, [desc], INT, static=True, object_abi=True,
                   runtime_check=lambda k: check if k == ('direct',7,0) else None)
    assert result['source'].count('@value') == 1
    method, cast, suffix = ('Int32BitsToSingle','int','U') if single else ('Int64BitsToDouble','long','UL')
    checks = [f'if (Run(System.BitConverter.{method}(unchecked(({cast})0x{int.from_bytes(s,"little"):x}{suffix}))) != {e}) return 1;'
              for s, e in zip(samples, expected)]
    run_managed(tmp_path, 'class Probe { static int Run('+name+' value) {\n'+result['source']+
                '\n} public static int Main() {\n'+'\n'.join(checks)+'\nreturn 0; } }')
