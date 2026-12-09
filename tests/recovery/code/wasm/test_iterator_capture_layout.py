"""Nested state machines can read the enclosing object's original private field."""
import hashlib,json,struct
from pathlib import Path
from types import SimpleNamespace
import pytest
from grea.recovery.code.wasm.method_fragments import prepare
from recovery.test_wasm_code_sources import section, uleb


@pytest.mark.parametrize('nested',[True,False])
def test_enclosing_capture_uses_metadata_access_not_a_public_only_layout(tmp_path,nested):
    strings=bytearray();names={}
    def name(s):
        if s not in names:names[s]=len(strings);strings.extend(s.encode()+b'\0')
        return names[s]
    types=[]
    for i,(ns,n,declaring,fs,fc,ms,mc,parent)in enumerate([('Game','Host',-1,0,1,0,1,2),('','<Run>d__1'if nested else'Other',0 if nested else-1,1,1,1,1,2),('System','Object',-1,2,0,2,0,-1)]):
        types.append(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII',name(n),name(ns),i,declaring,parent,-1,-1,3 if i==1 and nested else 1,fs,ms,0,0,0,-1,0,0,mc,0,fc,0,0,0,0,0,0,0x02000001+i))
    methods=b''.join(struct.pack('<IiiiiIHHHH',name('Read'),i,4,0,-1,0x06000001+i,6,0,65535,0)for i in range(2))
    fields=struct.pack('<IiI',name('stored'),4,0x04000001)+struct.pack('<IiI',name('<>4__this'),0,0x04000002)
    raw=bytearray(8+31*8);pairs=[(len(raw),0)]*31
    for table,data in [(2,strings),(5,methods),(11,fields),(19,b''.join(types))]:pairs[table]=(len(raw),len(data));raw.extend(data)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for i,pair in enumerate(pairs):struct.pack_into('<II',raw,8+i*8,*pair)
    memory=bytearray(512)
    def put(at,*values):struct.pack_into('<'+'I'*len(values),memory,at,*values)
    put(32+24,5,128);put(32+40,3,192);put(192,400,404,0);put(400,8,8)
    for i,kind in enumerate([18,18,28,1,8]):put(128+i*4,256+i*8);put(256+i*8,i if i<3 else 0,kind<<16|(1 if i==4 else 6))
    # The public method is not a getter adapter for the private field.
    bodies=[bytes.fromhex('0041000b'),bytes.fromhex('0020002802082802080b')]
    wasm=b'\0asm\1\0\0\0'+section(1,bytes.fromhex('0160027f7f017f'))+section(3,b'\2\0\0')+section(4,b'\1\x70\0\2')+section(5,b'\1\0\1')+section(9,bytes.fromhex('010041000b020001'))+section(10,b'\2'+b''.join(uleb(len(b))+b for b in bodies))+section(11,b'\1\0\x41\0\x0b'+uleb(len(memory))+memory)
    dump='''// Image 0: Game.dll - 0
// Namespace: Game
public class Host // TypeDefIndex: 0
{
private int stored; // 0x8
// RVA: 0x0
public int Read() { }
}
// Namespace:
private sealed class OWNER // TypeDefIndex: 1
{
public Game.Host <>4__this; // 0x8
// RVA: 0x1
public int Read() { }
}
// Namespace: System
public class Object // TypeDefIndex: 2
{
}
'''.replace('OWNER','Host.<Run>d__1'if nested else'Other').replace('// Namespace:\n','// Namespace: \n')
    def pin(n,data):
        p=tmp_path/n;p.write_bytes(data);return dict(path=str(p),sha256=hashlib.sha256(data).hexdigest())
    spec=dict(schemaVersion=1,profile='instance-state-v1',metadata=pin('metadata',raw),dump=pin('dump',dump.encode()),segments=[pin('module',wasm)],metadataRegistrationAddress=32,methods=[1])
    p=pin('request.json',json.dumps(spec).encode());result=prepare(SimpleNamespace(manifest=p['path'],expected_manifest=p['sha256'],output=str(tmp_path/'out')));r=json.loads(Path(result['report']).read_text())
    assert result['blockedMethods']==int(not nested)
    if nested:assert '.@stored'in r['methods'][0]['source']
