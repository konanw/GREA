import argparse
import base64
import hashlib
import json
import struct
from pathlib import Path

import pytest

from grea.recovery.code.wasm.record_validation import prepare
from grea.recovery.code.wasm.record_code import prepare as generate
from grea.recovery.code.wasm.record_vectors import vectors, WIDTHS
from recovery.code.wasm.test_record_code import fixture
from recovery.test_wasm_code_sources import section, uleb


def test_independent_wire_extremes_and_distinct_field_vectors():
    fields=[dict(name='f'+str(i),kind=k)for i,k in enumerate(WIDTHS)]
    rows=vectors('Example.Row',fields)
    assert len(rows)==6
    for row in rows:
        assert base64.b64decode(row['wire'])==b''.join(bytes.fromhex(x)for x in row['bits'])
    assert rows[1]['bits'][-1]=='80000000'  # -0.0 bits, never compared numerically to +0.
    assert rows[2]['bits'][3]=='80000000' and rows[1]['bits'][6]=='ffffffffffffffff'
    repeated=[dict(name='A',kind='uint'),dict(name='B',kind='uint')]
    assert vectors('X',repeated)[4]['bits'][0]!=vectors('X',repeated)[4]['bits'][1]
    with pytest.raises(ValueError):vectors('X',[dict(name='A',kind='string')])


def complete_source(tmp_path):
    spec,args=fixture(tmp_path)
    # Extend the independent synthetic source to the five original record members.
    raw=bytearray((tmp_path/'metadata').read_bytes());table=struct.unpack_from('<I',raw,8+19*8)[0]
    for ti,start,count in [(0,0,5),(1,5,0),(2,5,1),(3,6,1),(4,7,0),(5,7,0)]:
        struct.pack_into('<i',raw,table+ti*88+36,start);struct.pack_into('<H',raw,table+ti*88+64,count)
    at,size=struct.unpack_from('<II',raw,8+2*8);strings=raw[at:at+size]+b'create\0print\0'
    struct.pack_into('<II',raw,8+2*8,len(raw),len(strings));raw.extend(strings)
    at,size=struct.unpack_from('<II',raw,8+5*8);ms=raw[at:at+size]
    extra=struct.pack('<IiiiiIHHHH',len(strings)-13,0,8,0,-1,0x06000006,6,0,0,0)+struct.pack('<IiiiiIHHHH',len(strings)-6,0,4,0,-1,0x06000007,6,0,0,3)
    data=ms[:3*32]+extra+ms[3*32:];struct.pack_into('<II',raw,8+5*8,len(raw),len(data));raw.extend(data)
    (tmp_path/'metadata').write_bytes(raw);spec['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    dump=(tmp_path/'dump').read_text().replace('// RVA: 0x3 Offset: 0x3','// RVA: 0x5 Offset: 0x5').replace('// RVA: 0x4 Offset: 0x4','// RVA: 0x6 Offset: 0x6').replace('public void .ctor() { }','public void .ctor() { }\n// RVA: 0x3 Offset: 0x3\npublic void create() { }\n// RVA: 0x4 Offset: 0x4\npublic Code print(object output, int indent, char separator) { }')
    (tmp_path/'dump').write_text(dump, newline="\n");spec['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
    memory=(tmp_path/'module').read_bytes()[-1024:]
    bodies=[bytes.fromhex(h)for h in ['0020012000280208410010060b','002001200041086a410010050b','000b','000b','0041000b','0041000b','0041000b']]
    wasm=b'\0asm\1\0\0\0'+section(1,uleb(3)+bytes.fromhex('60057f7f7f7f7f017f60027f7f0060037f7f7f017f'))+section(3,bytes([7,0,0,1,1,0,2,2]))+section(4,bytes([1,0x70,0,7]))+section(5,bytes([1,0,1]))+section(9,bytes.fromhex('010041000b0700010203040506'))+section(10,uleb(7)+b''.join(uleb(len(b))+b for b in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    (tmp_path/'module').write_bytes(wasm);spec['segments'][0]['sha256']=hashlib.sha256(wasm).hexdigest()
    r=generate(args());assert r['generatedMethods']==5
    return spec


def validation_args(tmp_path):
    complete_source(tmp_path)
    def pin(p):return dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    evidence=tmp_path/'review';evidence.write_text('Independently reviewed numeric buffer behavior (synthetic fixture).')
    support=tmp_path/'support.cs';support.write_text('// pinned synthetic dependency')
    spec=dict(schemaVersion=1,typeIndices=[0],recordReport=pin(tmp_path/'out/record-code.json'),overlay=pin(tmp_path/'out/overlay.json'),bufferProfile=dict(format='fixed-width-big-endian-v1',reader=dict(type='Example.Reader',assembly='Example',position='position',seek='seek'),writer=dict(type='Example.Writer',assembly='Example',position='position',seek='reserve'),success=0,writeInsufficient=-1,readInsufficient=0,nullArgument=-22,insufficientReadOut='zero',insufficientAdvance=False,reviewedEvidence=pin(evidence),supportFiles=[pin(support)]))
    def args():
        p=tmp_path/'validation.json';p.write_text(json.dumps(spec));return argparse.Namespace(manifest=str(p),expected_manifest=hashlib.sha256(p.read_bytes()).hexdigest(),output=str(tmp_path/'validation'))
    return spec,args


def test_pinned_source_records_produce_independent_native_test_plan(tmp_path):
    _,args=validation_args(tmp_path);r=prepare(args());assert r['preparedMethods']==5 and r['preparedTypes']==1 and not r['projectChanged']
    plan=json.loads((tmp_path/'validation/vectors.json').read_text());row=plan['types'][0]
    assert row['fields']==[dict(name='Value',kind='uint',width=4)]
    assert base64.b64decode(row['vectors'][2]['wire'])==b'\x80\0\0\0'
    assert (tmp_path/'validation/GreaRecordValidation.cs').is_file()


@pytest.mark.parametrize('change',['source-drift','support-drift','empty-review','unknown-profile','duplicate-types','wrong-buffer'])
def test_validation_refuses_drift_and_unsupported_contracts(tmp_path,change):
    spec,args=validation_args(tmp_path)
    if change=='source-drift':next((tmp_path/'out/templates').rglob('*.cs')).write_text('wrong')
    elif change=='support-drift':(tmp_path/'support.cs').write_text('changed')
    elif change=='empty-review':
        (tmp_path/'review').write_text('');spec['bufferProfile']['reviewedEvidence']['sha256']=hashlib.sha256(b'').hexdigest()
    elif change=='unknown-profile':spec['bufferProfile']['format']='guess'
    elif change=='duplicate-types':spec['typeIndices']=[0,0]
    else:spec['bufferProfile']['reader']['type']='Other.Reader'
    with pytest.raises(ValueError):prepare(args())
    assert not(tmp_path/'validation').exists()


def test_wire_expectations_do_not_follow_tampered_generator_operations(tmp_path):
    spec,args=validation_args(tmp_path)
    report=tmp_path/'out/record-code.json';data=json.loads(report.read_text())
    next(m for m in data['methods']if m['kind']=='field-codec')['operations'][0]['field']='WrongField'
    report.write_text(json.dumps(data));spec['recordReport']['sha256']=hashlib.sha256(report.read_bytes()).hexdigest()
    result=prepare(args());assert result['preparedTypes']==0 and result['status']=='partial'
    report=json.loads((tmp_path/'validation/record-validation.json').read_text())
    assert 'independent metadata field order' in report['blockedTypes'][0]['reason']
