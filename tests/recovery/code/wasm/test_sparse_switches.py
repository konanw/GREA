import hashlib
import json
import shutil
import subprocess

import pytest

from grea.recovery.code.wasm.wasm_code_sources import _scan_wasm
from grea.recovery.code.wasm.wasm_memory_image import enable_initial_memory
from grea.recovery.code.wasm.wasm_metadata import DataImage
from grea.recovery.code.wasm.wasm_sparse_switches import lookup
from grea.recovery.code.wasm.wasm_lookup_tables import terminal_reader
from grea.recovery.code.wasm.wasm_receiver_bodies import collect, insert, lookup_reader_forwarder
from grea.recovery.code.wasm.wasm_state_ir import lower
from grea.recovery.code.wasm.wasm_inspection import leb
from recovery.test_wasm_code_sources import section
from recovery.code.wasm.test_wasm_forwarders import c
from recovery.code.wasm.test_erased_receiver import run_managed

ADDRESS=131072+96
INT=dict(identity='int',type='int',storage='int')


def reader(address, *, limit=3):
    # Store the selected value in a local on either branch, then return it.
    return (b'\1\1\x7f\x20\0'+c(limit)+b'\x4d\x04\x40\x20\0'+c(2)+b'\x74'+c(address)
            +b'\x6a\x28\2\0\x21\1\x05'+c(-1)+b'\x21\1\x0b\x20\1\x0b')


def module(tmp_path, *, second=None, extra=None, pointer=False, initialized=True, exposed=False, segments=None, count=4):
    first = reader(ADDRESS, limit=count-1)
    bodies=[first,second or first]
    if extra:bodies.append(extra)
    code=leb(len(bodies))+b''.join(leb(len(body))+body for body in bodies)
    if segments is None:
        segments=[(ADDRESS-8,b'init'),(ADDRESS+8,(3).to_bytes(4,'little')+(7).to_bytes(4,'little'))]
    if pointer:segments.append((1233,ADDRESS.to_bytes(4,'little')))
    data=leb(len(segments))+b''.join(b'\0'+c(at)+b'\x0b'+leb(len(blob))+blob for at,blob in segments)
    exports = (b'\2\4read\0\0\3mem\2\0' if exposed else b'\1\4read\0\0')
    raw=(b'\0asm\1\0\0\0'+section(1,bytes.fromhex('0160017f017f'))
         +section(3,leb(len(bodies))+bytes(len(bodies)))+section(5,b'\1\0\3')
         +section(7,exports)+section(10,code)+section(11,data))
    pin=hashlib.sha256(raw).hexdigest()
    (tmp_path/'original.wasm').write_bytes(raw)
    image=DataImage();image.add(raw)
    if initialized:
        (tmp_path/'loader.txt').write_bytes(b'source-owned memory')
        review=hashlib.sha256(b'source-owned memory').hexdigest()
        enable_initial_memory(image,tmp_path,dict(segments=[dict(path='original.wasm',sha256=pin)],
                              staticMemoryInitialization=dict(definitionSegmentSha256=pin,bindings=[],
                                                              reviewedEvidence=dict(path='loader.txt',sha256=review))))
    return lookup(image,{pin:{v['functionIndex']:v for v in _scan_wasm(raw)[0]}},{pin:raw},ADDRESS,count,lambda _:False)


def test_sparse_switch_requires_independent_bounded_readers_and_nonescaping_address(tmp_path):
    recovered=module(tmp_path)
    assert recovered['words']==[0,0,3,7]
    source=recovered['source']
    assert source['completeAtDefinitionInstantiation'] and source['zeroWordIndices']==[0,1]
    write,=source['activeDataWrites']
    assert (write['dataSegmentIndex'],write['address'],write['length'])==(1,ADDRESS+8,8)
    assert write['segmentSha256']==source['memoryDefinition']
    for kw in [dict(initialized=False),dict(second=reader(ADDRESS,limit=2)),dict(pointer=True),
               dict(extra=b'\0'+c(ADDRESS+4)+b'\x0b'),
               dict(extra=b'\0'+c(5)+c(12)+b'\x36\2'+leb(ADDRESS)+c(0)+b'\x0b')]:
        assert module(tmp_path,**kw) is None


def test_sparse_initial_values_are_not_constants_in_writable_memory(tmp_path):
    # Both writers can update the first word without materializing its address.
    offset_store = b'\0'+c(ADDRESS-16)+c(29)+b'\x36\2'+leb(16)+c(0)+b'\x0b'
    indirect_store = b'\0\x20\0'+c(29)+b'\x36\2\0'+c(0)+b'\x0b'
    assert module(tmp_path,extra=offset_store) is None
    assert module(tmp_path,extra=indirect_store) is None
    assert module(tmp_path,exposed=True) is None


def test_static_lookup_allows_disjoint_stores_and_respects_later_active_data(tmp_path):
    # The memarg offset is applied after the base's wrapping i32 arithmetic.
    address = c(-1) + c(ADDRESS - 31) + b'\x6a'
    disjoint = b'\0' + address + c(29) + b'\x36\2' + leb(28) + c(0) + b'\x0b'
    straddling = b'\0' + address + b'\x42\x1d\x37\3' + leb(28) + c(0) + b'\x0b'
    assert module(tmp_path, extra=disjoint)['words'] == [0, 0, 3, 7]
    assert module(tmp_path, extra=straddling) is None

    masked = b'\0\x20\0' + c(7) + b'\x71' + c(ADDRESS-15) + b'\x6a' + c(9)
    assert module(tmp_path, extra=masked + b'\x36\2\0' + c(0) + b'\x0b')['words'] == [0, 0, 3, 7]
    assert module(tmp_path, extra=masked + b'\x36\2\6' + c(0) + b'\x0b') is None

    # The first word spans two active segments, then one byte is overwritten.
    segments = [(ADDRESS, b'\x11\x22'), (ADDRESS+2, b'\x33\x44'+bytes(12)), (ADDRESS+1, b'\x55')]
    assert module(tmp_path, segments=segments, extra=disjoint) == [0x44335511, 0, 0, 0]
    assert module(tmp_path, segments=segments, extra=straddling) is None
    assert module(tmp_path, segments=segments, exposed=True) is None


def test_sparse_switch_matches_original_machine_for_all_entries_and_bounds(tmp_path):
    observed=module(tmp_path)
    node=shutil.which('node')
    if not node:pytest.skip('Node.js unavailable')
    values=[-(1<<31),-1,0,1,2,3,4,5,(1<<31)-1]
    js="""const fs=require('fs'); const m=new WebAssembly.Instance(new WebAssembly.Module(fs.readFileSync('original.wasm')));
console.log(JSON.stringify(JSON.parse(process.argv[1]).map(x=>m.exports.read(x))));"""
    expected=json.loads(subprocess.check_output([node,'-e',js,json.dumps(values)],cwd=tmp_path))
    assert expected==[-1,-1,0,0,3,7,-1,-1,-1]
    result=lower(reader(ADDRESS),{},[dict(INT,name='n')],INT,static=True,object_abi=True,
                 static_words=lambda a,n:observed if (a,n)==(ADDRESS,4) else None)
    op,=[op for op in result['stateIR']['operations'] if op['kind']=='lookup-table']
    assert op['sparseInitialData']['zeroWordIndices']==[0,1]
    source='''class Probe {
        static int Read(int n) { BODY }
        static int Main() {
            int[] values={VALUES}, expected={EXPECTED};
            for(int i=0;i<values.Length;++i) if(Read(values[i])!=expected[i]) return 1;
            return 0;
        }
    }'''.replace('BODY',result['source']).replace('VALUES',','.join(map(str,values))).replace('EXPECTED',','.join(map(str,expected)))
    run_managed(tmp_path,source)


def test_terminal_table_reader_requires_exact_bounds_address_and_word_return():
    body=(b'\0\x20\0'+c(3)+b'\x4d\x04\x40\x20\0'+c(2)+b'\x74'+c(ADDRESS)
          +b'\x6a\x28\2\0\x0f\x0b'+c(-1)+b'\x0f\x0b')
    signature=dict(params=[127,127],results=[127])
    assert terminal_reader(body,signature,ADDRESS,4)==dict(address=ADDRESS,entries=4,elementBytes=4,default=-1)
    assert terminal_reader(body,signature,ADDRESS+4,4) is None
    assert terminal_reader(body,signature,ADDRESS,3) is None
    assert terminal_reader(body,dict(params=[127],results=[127]),ADDRESS,4) is None
    replaced=body.replace(b'\x4d\x04',b'\x4c\x04')  # Signed bounds do not exclude a negative index.
    assert terminal_reader(replaced,signature,ADDRESS,4) is None
    replaced=body.replace(b'\x28\2\0',b'\x28\2\4')
    assert terminal_reader(replaced,signature,ADDRESS,4) is None


@pytest.mark.parametrize('file_scoped',[False,True])
def test_lookup_forwarder_keeps_live_memory_in_the_original_assembly(tmp_path,file_scoped):
    word=dict(INT,name='n')
    enum=dict(type='Example.Index',identity='17:0',storage='enum',enumUnderlying='int')
    target=dict(metadataMethodIndex=8,owner='Example.Table',name='Read',parameters=[enum],result=INT,evidence={})
    target['lookupReaderForwarder']=lookup_reader_forwarder(target,4,'Provider.dll')
    body=lower(reader(ADDRESS),{},[word],INT,static=True,object_abi=True,static_words=lambda a,n:None,
               lookup_call=lambda a,n:target if (a,n)==(ADDRESS,4) else None)
    assert body['dependenciesNotClaimedRestored']==[8]
    assert [op['kind'] for op in body['stateIR']['operations'] if op['kind'].startswith('lookup-table')]==['lookup-table-call']
    projections=collect([body])
    assert set(projections[4])=={('lookup-reader',8)}
    provider='''namespace Example {
        public enum Index : int { First }
        internal static class Table {
            internal static int[] Words;
            internal static int Read(Index n) { return Words[(int)n]; }
        }
        public static class Control {
            public static void Start() { Table.Words=new int[] {0,0,3,7}; }
            public static void Write(int n, int v) { Table.Words[n]=v; }
        }
    }'''
    if file_scoped:
        provider=provider.replace('namespace Example {','namespace Example;',1).rstrip()[:-1]
    provider=insert(provider,'Example.Table',projections[4])
    assert provider==insert(provider,'Example.Table',projections[4])
    source='''class Probe {
        static int Read(int n) { BODY }
        public static int Main() {
            Example.Control.Start();
            if(Read(0)!=0 || Read(3)!=7 || Read(-1)!=-1 || Read(4)!=-1) return 1;
            Example.Control.Write(0,int.MinValue);
            if(Read(0)!=int.MinValue) return 2;
            Example.Control.Start();
            return Read(0)==0 ? 0 : 3;
        }
    }'''.replace('BODY',body['source'])
    run_managed(tmp_path,source,library_source=provider)
