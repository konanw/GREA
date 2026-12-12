"""End-to-end record generation using synthetic pinned IL2CPP/WASM evidence."""
import argparse
import hashlib
import json
import struct

import pytest

from grea.recovery.code.wasm.record_code import prepare
from recovery.test_wasm_code_sources import section, uleb
from recovery.code.wasm.test_wasm_forwarders import leb


def fixture(tmp_path, *, bad_offset=False, unknown_body=False, field_static=False):
    strings=bytearray(); offsets={}
    def name(s):
        if s not in offsets: offsets[s]=len(strings);strings.extend(s.encode()+b'\0')
        return offsets[s]
    # Source TypeDefs: record, Object, reader, writer, error enum, interface.
    types=[]
    for i,(n,ns,parent,flags,fs,fc,ms,mc,iface) in enumerate([
        ('Row','Example',1,1,0,1,0,3,0),('Object','System',-1,1,1,0,3,0,-1),
        ('Reader','Example',1,1,1,0,3,1,-1),('Writer','Example',1,1,1,0,4,1,-1),
        ('Code','Example',1,1,1,1,5,0,-1),('IRecord','Example',-1,0xa1,2,0,5,0,-1)]):
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),i,-1,parent,-1,-1,flags,fs,ms,0,0,0,iface,0,0,mc,0,fc,0,0,0,1 if iface==0 else 0,0,0,0x02000001+i))
    methods=[]
    for i,(n,owner,ret,pc) in enumerate([('pack',0,4,3),('unpack',0,4,3),('.ctor',0,8,0),('readUInt32',2,4,1),('writeUInt32',3,4,1)]):
        methods.append(struct.pack('<IiiiiIHHHH',name(n),owner,ret,0,-1,0x06000001+i,6,0,0,pc))
    fields=struct.pack('<IiI',name('Value'),6,0x04000001)+struct.pack('<IiI',name('value__'),7,0x04000002)
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,contents in [(2,strings),(5,b''.join(methods)),(11,fields),(16,struct.pack('<i',5)),(19,b''.join(types))]:
        pairs[table]=(len(raw),len(contents));raw.extend(contents)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(1024)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*values)
    registration=32;put(registration+24,9,128);put(registration+40,6,192)
    for i in range(9):
        put(128+i*4,256+i*8);kind=9 if i==6 else 8 if i==7 else 1 if i==8 else 17 if i==4 else 18
        put(256+i*8,i,kind<<16 | (22 if field_static and i==6 else 6))
    for i in range(6):put(192+i*4,400+i*8)
    put(400,12 if bad_offset else 8);put(432,0)
    # Actual scalar codec calls helpers 3 and 4; table slots equal indices.
    pack=bytes.fromhex('0020012000280208410010040b');unpack=bytes.fromhex('002001200041086a410010030b')
    if unknown_body:unpack=bytes.fromhex('00410140000b')
    bodies=[pack,unpack,bytes.fromhex('00010b'),bytes.fromhex('0041000b'),bytes.fromhex('0041000b')]
    type_section=uleb(3)+bytes.fromhex('60057f7f7f7f7f017f60027f7f0060037f7f7f017f')
    wasm=b'\0asm\1\0\0\0'+section(1,type_section)+section(3,bytes([5,0,0,1,2,2]))+section(4,bytes([1,0x70,0,5]))+section(5,bytes([1,0,1]))+section(9,bytes.fromhex('010041000b050001020304'))+section(10,uleb(5)+b''.join(uleb(len(b))+b for b in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    dump='''// Namespace: Example
public class Row : IRecord // TypeDefIndex: 0
{
public uint Value; // 0x8
// RVA: 0x0 Offset: 0x0
public Code pack(Writer dest, uint version, object stack) { }
// RVA: 0x1 Offset: 0x1
public Code unpack(Reader source, uint version, object stack) { }
// RVA: 0x2 Offset: 0x2
public void .ctor() { }
}
// Namespace: System
public class Object // TypeDefIndex: 1
{
}
// Namespace: Example
public class Reader // TypeDefIndex: 2
{
// RVA: 0x3 Offset: 0x3
public Code readUInt32(out uint value) { }
}
// Namespace: Example
public class Writer // TypeDefIndex: 3
{
// RVA: 0x4 Offset: 0x4
public Code writeUInt32(uint value) { }
}
// Namespace: Example
public enum Code // TypeDefIndex: 4
{
public int value__; // 0x0
}
// Namespace: Example
public interface IRecord // TypeDefIndex: 5
{
}
'''
    def pin(path,content):
        (tmp_path/path).write_bytes(content);return dict(path=path,sha256=hashlib.sha256(content).hexdigest())
    spec=dict(schemaVersion=1,metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=registration,contracts=dict(readBuffer=dict(type='Example.Reader',typeIndex=2),writeBuffer=dict(type='Example.Writer',typeIndex=3),errorEnum=dict(type='Example.Code',typeIndex=4),interfaces=[dict(type='Example.IRecord',typeIndex=5)]),types=[dict(type='Example.Row',typeIndex=0,asset='Assets/Game/Scripts/Recovered.Example/Example/Row.cs',guid='c'*32,targetAssembly='Recovered.Example')])
    def args(value=spec,output='out'):
        path=tmp_path/'request.json';path.write_text(json.dumps(value));return argparse.Namespace(manifest=str(path),expected_manifest=hashlib.sha256(path.read_bytes()).hexdigest(),output=str(tmp_path/output))
    return spec,args


def test_pinned_record_generates_complete_class_and_body_evidence(tmp_path):
    spec,args=fixture(tmp_path);r=prepare(args());assert r['generatedTypes']==1 and r['generatedMethods']==3 and not r['projectChanged']
    out=tmp_path/'out';report=json.loads((out/'record-code.json').read_text());assert len(report['bufferCalls'])==2
    source=(out/'templates'/spec['types'][0]['asset']).read_text()
    assert 'dest.writeUInt32(this.@Value)'in source and 'source.readUInt32(out this.@Value)'in source
    assert 'public Row()'in source and 'NotImplementedException'not in source
    assert len(json.loads((out/'expected-method-signatures.json').read_text())['methods'])==3


@pytest.mark.parametrize('mutation',['bad_offset','unknown_body','field_static'])
def test_unsupported_member_blocks_whole_class_without_partial_stub(tmp_path,mutation):
    _,args=fixture(tmp_path,**{mutation:True});r=prepare(args());assert r['generatedTypes']==r['generatedMethods']==0
    report=json.loads((tmp_path/'out/record-code.json').read_text());assert len(report['blockedTypes'])==1
    assert not(tmp_path/'out/templates').exists()


def test_tampered_sources_duplicate_types_and_request_pins_rejected(tmp_path):
    spec,args=fixture(tmp_path);a=args();a.expected_manifest='0'*64
    with pytest.raises(ValueError,match='fingerprint'):prepare(a)
    spec['types']*=2
    with pytest.raises(ValueError,match='Distinct'):prepare(args())
    spec['types']=spec['types'][:1];(tmp_path/'module').write_bytes(b'changed')
    with pytest.raises(ValueError,match='fingerprint'):prepare(args())
    assert not(tmp_path/'out').exists()


def test_destination_escape_rejected(tmp_path):
    spec,args=fixture(tmp_path);spec['types'][0]['asset']='Assets/Game/Scripts/../../outside/Row.cs'
    with pytest.raises(ValueError,match='destination'):prepare(args())
    assert not(tmp_path/'outside').exists()


def test_explicit_data_holder_emits_only_complete_constructor_class(tmp_path):
    spec,args=fixture(tmp_path);spec['types'][0]['dataHolder']=True
    raw=bytearray((tmp_path/'metadata').read_bytes());table=struct.unpack_from('<I',raw,8+19*8)[0]
    struct.pack_into('<i',raw,table+36,2);struct.pack_into('<H',raw,table+64,1);struct.pack_into('<H',raw,table+76,0)
    (tmp_path/'metadata').write_bytes(raw);spec['metadata']['sha256']=hashlib.sha256(raw).hexdigest()
    dump=(tmp_path/'dump').read_text();a=dump.index('// RVA: 0x0');z=dump.index('// RVA: 0x2');dump=(dump[:a]+dump[z:]).replace('public class Row : IRecord','public class Row');(tmp_path/'dump').write_text(dump, newline="\n");spec['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
    r=prepare(args());assert r['generatedMethods']==1 and r['generatedTypes']==1
    assert 'public class Row {'in(tmp_path/'out/templates'/spec['types'][0]['asset']).read_text()


def test_data_holder_cannot_hide_non_constructor_members(tmp_path):
    spec,args=fixture(tmp_path);spec['types'][0]['dataHolder']=True
    r=prepare(args());assert r['generatedTypes']==0


@pytest.mark.parametrize('mutation',['wrong-version-type','foreign-helper','helper-body-drift'])
def test_record_abi_and_runtime_bindings_fail_closed(tmp_path,mutation):
    spec,args=fixture(tmp_path)
    if mutation=='wrong-version-type':
        dump=(tmp_path/'dump').read_text().replace('uint version','int version')
        (tmp_path/'dump').write_text(dump, newline="\n");spec['dump']['sha256']=hashlib.sha256(dump.encode()).hexdigest()
        r=prepare(args());assert r['generatedTypes']==0
    else:
        spec['runtimeHelpers']=[dict(role='initializeMetadata',moduleSha256='0'*64 if mutation=='foreign-helper'else spec['segments'][0]['sha256'],functionIndex=3,sha256='0'*64)]
        with pytest.raises(ValueError,match='Runtime helper'):prepare(args())
        assert not(tmp_path/'out').exists()
