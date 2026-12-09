import hashlib
import json
import pytest
from grea.recovery.code.wasm.wasm_memory_image import enable_initial_memory, memory_contract
from grea.recovery.code.wasm.wasm_metadata import DataImage
from recovery.test_wasm_code_sources import section
from grea.recovery.code.wasm.wasm_inspection import leb


def text(s):return leb(len(s))+s.encode()


def module(*,imported=False,start=False):
    memory=section(2,b'\1'+text('primary')+text('memory')+b'\2\1\1\2')if imported else section(5,b'\1\1\1\2')+section(7,b'\1'+text('mem')+b'\2\0')
    return b'\0asm\1\0\0\0'+memory+(section(8,b'\0')if start else b'')+section(11,b'\1\0\x41\x10\x0b\3\x78\x56\x34')


def fixture(tmp_path):
    image=DataImage();segments=[]
    for n,b in enumerate([module(),module(imported=True)]):
        p=tmp_path/str(n);p.write_bytes(b);segments.append(dict(path=str(p),sha256=hashlib.sha256(b).hexdigest()));image.add(b)
    review=tmp_path/'review';review.write_text('Pinned loader review: primary.memory receives the source-defined exported memory.')
    spec=dict(segments=segments,staticMemoryInitialization=dict(definitionSegmentSha256=segments[0]['sha256'],bindings=[dict(segmentSha256=segments[1]['sha256'],importModule='primary',importName='memory',exportName='mem')],reviewedEvidence=dict(path=str(review),sha256=hashlib.sha256(review.read_bytes()).hexdigest())))
    return image,spec


def test_source_defined_zero_tail_is_proven_and_default_stays_strict(tmp_path):
    image,spec=fixture(tmp_path)
    with pytest.raises(ValueError,match='not covered'):image.word(16)
    enable_initial_memory(image,tmp_path,spec)
    assert image.word(16)==0x345678 and image.word(20)==0 and 19 in image.zero_reads
    assert image.initialization_evidence['sourceExecuted']is False
    with pytest.raises(ValueError,match='not covered'):image.word(65536)


@pytest.mark.parametrize('key,value',[('exportName','wrong'),('importName','wrong'),('importModule','wrong'),('segmentSha256','0'*64)])
def test_unknown_import_or_export_never_gains_zero_initialization(tmp_path,key,value):
    image,spec=fixture(tmp_path);spec['staticMemoryInitialization']['bindings'][0][key]=value
    with pytest.raises(ValueError):enable_initial_memory(image,tmp_path,spec)
    with pytest.raises(ValueError):image.word(16)


def test_missing_review_wrong_order_and_start_are_refused(tmp_path):
    image,spec=fixture(tmp_path);spec['staticMemoryInitialization']['reviewedEvidence']['sha256']='0'*64
    with pytest.raises(ValueError):enable_initial_memory(image,tmp_path,spec)
    image,spec=fixture(tmp_path);spec['segments'].reverse()
    with pytest.raises(ValueError,match='precede'):enable_initial_memory(image,tmp_path,spec)
    with pytest.raises(ValueError,match='start function'):memory_contract(module(start=True))
