import argparse
import hashlib
import json
import struct
from pathlib import Path

import pytest

from grea.recovery.code.wasm.method_fragments import member, prepare
from recovery.test_wasm_code_sources import fixture_metadata, section


def test_member_preserves_default_evidence_without_illegal_optional_order():
    source, result, args, defaults = member('public int Decode(string file, bool large = False, string entry, byte[] bytes) { }','return -1;')
    assert source=='public int Decode(string file, bool large, string entry, byte[] bytes) { return -1; }'
    assert defaults==[dict(parameter='large',sourceDefault='False')]
    assert member('public override int get_Count() { }','return 1;')[0]=='public override int Count { get { return 1; } }'
    assert member('public bool Test(Object obj) { }','return false;')[2]=='UnityEngine.Object obj'
    with pytest.raises(ValueError):member('public bool Run(out int value) { }','return false;')


def fixture(tmp_path):
    def pin(name,data):
        p=tmp_path/name;p.write_bytes(data);return dict(path=name,sha256=hashlib.sha256(data).hexdigest())
    # A real valid zero-argument i32-returning module with an active table slot.
    wasm=b'\0asm\x01\0\0\0'+section(1,b'\x01\x60\x00\x01\x7f')+section(3,b'\x01\x00')+section(4,b'\x01\x70\x00\x04')+section(9,bytes.fromhex('010041030b0100'))+section(10,bytes.fromhex('01040041010b'))
    metadata=bytearray(fixture_metadata());method_offset,_=struct.unpack_from('<II',metadata,8+5*8);struct.pack_into('<H',metadata,method_offset+30,0)
    spec=dict(schemaVersion=1,metadata=pin('metadata',bytes(metadata)),dump=pin('dump',b'// Namespace: SampleCore\npublic class FP // TypeDefIndex: 0\n{\n// RVA: 0x3 Offset: 0x3\npublic static int op_Addition() { }\n}\n'),segments=[pin('module',wasm)],methods=[0])
    def args(data,name='out'):
        request=tmp_path/'request.json';request.write_text(json.dumps(data));return argparse.Namespace(manifest=str(request),expected_manifest=hashlib.sha256(request.read_bytes()).hexdigest(),output=str(tmp_path/name))
    return spec,args


def test_preparation_pins_raw_bodies_and_never_claims_original_types(tmp_path):
    spec,args=fixture(tmp_path);result=prepare(args(spec));doc=json.loads(Path(result['report']).read_text());assert result['methods']==1 and not result['originalTypesEmitted'] and not result['projectChanged'];row=doc['methods'][0]
    assert row['bodyHex']=='0041010b' and row['source']=='return 1;' and row['targetIntegration']=='not_applied'
    assert 'Method_0() { return 1; }' in (tmp_path/'out/GreaRecoveredMethodBodies.cs').read_text()
    assert 'class FP' not in (tmp_path/'out/fragments/0.cs.txt').read_text()


def test_preparation_rejects_tampered_input_and_duplicate_methods_before_output(tmp_path):
    spec,args=fixture(tmp_path)
    with pytest.raises(ValueError):prepare(args(dict(spec,methods=[0,0])))
    assert not(tmp_path/'out').exists()
    (tmp_path/'module').write_bytes(b'corrupt')
    with pytest.raises(ValueError,match='fingerprint'):prepare(args(spec))
    assert not(tmp_path/'out').exists()


def test_object_parameter_requires_exact_source_metadata_identity():
    from grea.recovery.code.wasm.method_fragments import validate_parameters
    raw=bytearray(128);struct.pack_into('<II',raw,88,112,12);struct.pack_into('<IIi',raw,112,0,0,42)
    method=dict(parameterStart=0,parameterCount=1)
    metadata=dict(types=[dict(byvalTypeIndex=42,namespace='UnityEngine',name='Object')])
    validate_parameters(bytes(raw),metadata,method,'public bool Test(Object value) { }')
    metadata['types'][0]['namespace']='System'
    with pytest.raises(ValueError,match='Ambiguous Object'):
        validate_parameters(bytes(raw),metadata,method,'public bool Test(Object value) { }')
    with pytest.raises(ValueError,match='count'):
        validate_parameters(bytes(raw),metadata,method,'public bool Test() { }')
