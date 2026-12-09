import argparse
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from grea.recovery.code.wasm.wasm_inspection import analysis_module, select_views, select_wat, inspect
from grea.recovery.code.wasm.wasm_code_sources import _scan_wasm
from recovery.test_wasm_code_sources import fixture_module, section


def sha(value):
    return hashlib.sha256(value).hexdigest()


def test_analysis_module_keeps_function_indices_and_exact_selected_body():
    # One imported function and two local functions; only local index 2 selected.
    raw = (b'\0asm\x01\0\0\0' + section(1, bytes.fromhex('016000017f'))
           + section(2, bytes.fromhex('01016501660000'))
           + section(3, bytes.fromhex('020000'))
           + section(10, bytes.fromhex('02040041010b040041020b')))
    body = bytes.fromhex('0041020b')
    reduced, found = analysis_module(raw, [dict(functionIndex=2, sha256=sha(body))])
    bodies, _, _ = _scan_wasm(reduced)
    assert [row['functionIndex'] for row in bodies] == [1, 2]
    assert reduced[bodies[0]['offset']:bodies[0]['offset']+bodies[0]['bytes']] == b'\0\0\x0b'
    assert bodies[1]['sha256'] == sha(body)
    assert found[2]['sha256'] == sha(body)
    assert raw.endswith(bytes.fromhex('0041020b'))  # immutable input


@pytest.mark.parametrize('selection', [[], [{'functionIndex': 999, 'sha256': 'a'*64}],
    [{'functionIndex': True, 'sha256': 'a'*64}], [{'functionIndex': 0, 'sha256': 'a'*64}],
    [{'functionIndex': 0, 'sha256': 'a'*64}]*2])
def test_reject_missing_ambiguous_or_changed_bodies(selection):
    raw, _, _, _ = fixture_module()
    with pytest.raises(ValueError):
        analysis_module(raw, selection)


def test_views_use_wabt_indices_including_multiline_export_headers():
    text = ('import function a_x():int; // func0\n'
            'function f_x(a:int) { // func1\n  unreachable;\n}\n'
            'export function randomName(\n a:int,\n b:int):int { // func2\n'
            '  if (a) {\n    return b;\n  }\n  return a;\n}\n'
            'unrelated module declaration;\n')
    views, names = select_views(text, {2})
    assert names == {'a_x': 0, 'f_x': 1, 'randomName': 2}
    assert views[2].startswith('export function randomName(')
    assert 'return b' in views[2] and 'unrelated' not in views[2]
    with pytest.raises(ValueError, match='Incomplete'):
        select_views(text, {3})


@pytest.mark.skipif(not shutil.which('wasm-decompile'), reason='WABT static provider unavailable')
def test_actual_static_provider_retains_exact_bytes_and_warns_about_float_display(tmp_path):
    # Decimal display is intentionally not trusted; exact IEEE bytes survive.
    body = b'\0\x43\0\0\x80\x3a\x0b'  # f32 1/1024
    raw = b'\0asm\x01\0\0\0' + section(1, bytes.fromhex('016000017d')) + section(3, b'\1\0') + section(10, bytes([1, len(body)])+body)
    source = tmp_path/'source.wasm'
    source.write_bytes(raw)
    manifest = tmp_path/'request.json'
    manifest.write_text(json.dumps(dict(schemaVersion=1, source=dict(path='source.wasm', sha256=sha(raw)), functions=[dict(functionIndex=0, sha256=sha(body))])))
    out = tmp_path/'result'
    result = inspect(argparse.Namespace(manifest=str(manifest), expected_manifest=sha(manifest.read_bytes()), output=str(out)))
    assert result['sourceExecuted'] is False and result['native'] == 'not_run'
    report = json.loads(Path(result['report']).read_text())
    assert report['functions'][0]['sha256'] == sha(body)
    assert (out/'0.body.bin').read_bytes() == body
    assert 'rounds float literals' in (out/'0.dcmp').read_text()
    assert 'rotations as shifts' in (out/'0.dcmp').read_text()
    assert 'shift signedness' in (out/'0.dcmp').read_text()
    assert 'required parentheses' in (out/'0.dcmp').read_text()
    assert 'f32.const 0x1p-10' in (out/'0.wat').read_text()
    assert report['functions'][0]['watSha256'] == sha((out/'0.wat').read_bytes())
    assert source.read_bytes() == raw


def test_wat_selection_excludes_unselected_functions_and_other_sections():
    wat = '(module\n  (import "e" "f" (func (;0;) (type 0)))\n  (func (;1;) (type 0)\n    unreachable)\n  (func (;2;) (type 0)\n    local.get 0\n    local.get 1\n    local.get 2\n    f32.add\n    f32.sub)\n  (memory (;0;) 1)\n)\n'
    view = select_wat(wat, {2})[2]
    assert 'f32.add\n    f32.sub' in view
    assert 'memory' not in view and 'import' not in view and 'unreachable' not in view
    with pytest.raises(ValueError, match='Incomplete'):
        select_wat(wat, {0})


@pytest.mark.skipif(not shutil.which('wasm-decompile') or not shutil.which('wasm2wat'), reason='WABT unavailable')
def test_paired_wat_retains_subtraction_of_sum_order(tmp_path):
    # a - (b + c): a=10,b=3,c=2 gives 5, while flattened a-b+c gives 9.
    body = bytes.fromhex('0020002001200292930b')
    raw = b'\0asm\x01\0\0\0' + section(1, bytes.fromhex('0160037d7d7d017d')) + section(3, b'\1\0') + section(10, bytes([1,len(body)])+body)
    (tmp_path/'source.wasm').write_bytes(raw)
    manifest=tmp_path/'request.json'
    manifest.write_text(json.dumps(dict(schemaVersion=1, source=dict(path='source.wasm',sha256=sha(raw)),functions=[dict(functionIndex=0,sha256=sha(body))])))
    out=tmp_path/'out'
    inspect(argparse.Namespace(manifest=str(manifest),expected_manifest=sha(manifest.read_bytes()),output=str(out)))
    wat=(out/'0.wat').read_text()
    assert wat.index('f32.add') < wat.index('f32.sub')
    assert (out/'0.body.bin').read_bytes()==body
    assert 'required parentheses' in (out/'0.dcmp').read_text()


@pytest.mark.skipif(not shutil.which('wasm-decompile') or not shutil.which('wasm2wat'), reason='WABT unavailable')
def test_same_function_index_in_different_modules_keeps_distinct_identities(tmp_path):
    identities=[]
    for value in (1,2):
        body=bytes([0,0x41,value,0x0b])
        raw=b'\0asm\x01\0\0\0'+section(1,bytes.fromhex('016000017f'))+section(3,b'\1\0')+section(10,bytes([1,len(body)])+body)
        source=tmp_path/f'source{value}.wasm';source.write_bytes(raw)
        request=tmp_path/f'request{value}.json';request.write_text(json.dumps(dict(schemaVersion=1,source=dict(path=source.name,sha256=sha(raw)),functions=[dict(functionIndex=0,sha256=sha(body))])))
        out=tmp_path/f'out{value}';inspect(argparse.Namespace(manifest=str(request),expected_manifest=sha(request.read_bytes()),output=str(out)))
        records=json.loads((out/'wasm-inspection.json').read_text())['functions'];assert records[0]['moduleSha256']==sha(raw) and records[0]['functionIndex']==0
        names=json.loads((out/'function-names.json').read_text());bound=json.loads((out/'function-identities.json').read_text())
        assert bound=={name:dict(moduleSha256=sha(raw),functionIndex=index)for name,index in names.items()}
        assert 'Source module SHA256: '+sha(raw)+'; functionIndex: 0' in (out/'0.dcmp').read_text()
        identities.append(next(iter(bound.values())))
    assert identities[0]['functionIndex']==identities[1]['functionIndex'] and identities[0]['moduleSha256']!=identities[1]['moduleSha256']


@pytest.mark.skipif(not shutil.which('wasm-decompile') or not shutil.which('wasm2wat'), reason='WABT unavailable')
def test_bound_forwarder_report_keeps_unsupported_function_manual(tmp_path):
    from recovery.code.wasm.test_wasm_forwarders import binding
    body = bytes.fromhex('0041010b')
    raw = b'\0asm\x01\0\0\0' + section(1, bytes.fromhex('016000017f')) + section(3,b'\1\0') + section(10,bytes([1,len(body)])+body)
    source=tmp_path/'source.wasm';source.write_bytes(raw)
    abi=binding();abi['moduleSha256']=sha(raw)
    spec=dict(schemaVersion=1,source=dict(path=source.name,sha256=sha(raw)),functions=[dict(functionIndex=0,sha256=sha(body))],forwarderBindings=abi)
    manifest=tmp_path/'request.json';manifest.write_text(json.dumps(spec));out=tmp_path/'out'
    inspect(argparse.Namespace(manifest=str(manifest),expected_manifest=sha(manifest.read_bytes()),output=str(out)))
    report=json.loads((out/'forwarder-analysis.json').read_text())
    assert report['recognized']==0 and report['manualReview']==1
    assert report['automaticSemanticProof'] is False and report['projectChanged'] is False
    assert report['methods'][0]['forwarderCandidate'] is None
    assert report['moduleSha256']==sha(raw) and source.read_bytes()==raw
    abi['moduleSha256']='f'*64;manifest.write_text(json.dumps(spec))
    with pytest.raises(ValueError,match='exact source module'):
        inspect(argparse.Namespace(manifest=str(manifest),expected_manifest=sha(manifest.read_bytes()),output=str(tmp_path/'wrong-module')))
    assert not (tmp_path/'wrong-module').exists()
