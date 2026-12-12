import hashlib,json
from pathlib import Path
import pytest
from grea.recovery.code.wasm.owner_candidates import prepare, render_owner
from grea.recovery.code.wasm.source_signatures import type_spelling_matches
from recovery.code.wasm.test_state_fragments import fixture as state_fixture
import struct

def fixture(tmp_path, **kwargs):
    spec,args=state_fixture(tmp_path, **kwargs)
    p=tmp_path/"metadata";raw=bytearray(p.read_bytes());so,ss=struct.unpack_from("<II",raw,24);strings=raw[so:so+ss]+b"Value\0";struct.pack_into("<II",raw,24,len(raw),len(strings));raw.extend(strings);po=len(raw);raw.extend(struct.pack("<IiiII",ss,0,1,0,0x17000001));struct.pack_into("<II",raw,40,po,20);to=struct.unpack_from("<I",raw,160)[0];struct.pack_into("<i",raw,to+44,0);struct.pack_into("<H",raw,to+66,1);p.write_bytes(raw);spec["metadata"]["sha256"]=hashlib.sha256(raw).hexdigest();return spec,args


def test_nested_type_spelling_requires_the_correct_owner_suffix():
    assert type_spelling_matches('UnityEngine.UI.Button.ButtonClickedEvent','Button.ButtonClickedEvent')
    assert not type_spelling_matches('UnityEngine.UI.Other.ButtonClickedEvent','Button.ButtonClickedEvent')


def test_whole_owner_keeps_methods_and_independently_verified_bodies(tmp_path):
    spec,args=fixture(tmp_path);spec.pop('methods');spec.pop('profile');spec['typeIndices']=[0]
    r=prepare(args(spec));report=json.loads(Path(r['report']).read_text());assert r['sourceOwners']==1 and r['sourceMethods']==3 and r['matchedMethods']==3
    row=report['owners'][0];assert row['allBodiesPresent']and not row['adoptable'];assert not report['projectChanged']
    text=(Path(r['report']).parent/row['candidate']).read_text();assert 'object Value { get { return this.@backing;'in text and 'Node()'in text


def test_declaration_only_contracts_never_run_or_claim_body_recovery(tmp_path,monkeypatch):
    spec,args=fixture(tmp_path);spec.pop('methods');spec['typeIndices']=[0];spec['declarationsOnly']=True
    monkeypatch.setattr('grea.recovery.code.wasm.owner_candidates.prepare_state',lambda *a:pytest.fail('Dependency declarations must not recover implementations'))
    result=prepare(args(spec));report=json.loads(Path(result['report']).read_text());row=report['owners'][0]
    assert report['declarationsOnly']and result['matchedMethods']==0 and result['ownersWithAllBodies']==0
    assert not row['allBodiesPresent']and len(row['missingMethods'])==3
    text=(Path(result['report']).parent/row['candidate']).read_text()
    assert 'GREA unrecovered source method'in text and 'object Value'in text
    with pytest.raises(ValueError,match='cannot include implementations'):
        prepare(args(dict(spec,bodyMethodIndices=[0]),'invalid'))


def test_unknown_body_is_explicitly_not_restored_and_complete_member_count_retained():
    code,missing=render_owner('public class A','Example','public int value; // 0x8\n',[dict(metadataMethodIndex=7,signature='public void Run() { }')],{})
    assert missing==[7]and 'throw new System.NotSupportedException' in code and 'GREA unrecovered source method 7'in code
    assert 'public int value;'in code


def test_unknown_or_nested_syntax_is_never_flattened_into_substitute_owner():
    for header in ['public enum A','private class Parent.A']:
        with pytest.raises(ValueError):render_owner(header,'Example','',[],{})
    with pytest.raises(ValueError):render_owner('public class A','Example','',[dict(metadataMethodIndex=1,signature='private void <Run>b__0() { }')],{})


def test_defaults_static_constructor_and_serializable_marker():
    code,missing=render_owner('public class A','Example','[Serializable]\npublic class A\n// Methods',[dict(metadataMethodIndex=1,signature='private static void .cctor() { }'),dict(metadataMethodIndex=2,signature='public void F(int i = 1) { }')],{1:'',2:'return;'})
    assert '[Serializable]'in code and 'static A()'in code and 'private static A()'not in code
    assert 'F(int i)'in code and not missing


def test_source_pins_and_selected_owner_budget_reject_before_output(tmp_path):
    spec,args=fixture(tmp_path);spec.pop('methods');spec['typeIndices']=[0]
    for patch in [dict(typeIndices=[]),dict(typeIndices=[0,0]),dict(typeIndices=[100]),dict(metadata={**spec['metadata'],'sha256':'0'*64})]:
        with pytest.raises(ValueError):prepare(args(dict(spec,**patch)))
    assert not(tmp_path/'out').exists()


def test_existing_serialization_attribute_is_retained_under_pinned_owner(tmp_path):
    spec,args=fixture(tmp_path);spec.pop('methods');spec['typeIndices']=[0]
    source=tmp_path/'current.cs';source.write_text('namespace Example { public class Node { [UnityEngine.SerializeField] private object backing; } }')
    spec['compatibilitySources']=[dict(typeIndex=0,path=str(source),sha256=hashlib.sha256(source.read_bytes()).hexdigest())]
    result=prepare(args(spec));r=json.loads(Path(result['report']).read_text())['owners'][0]
    assert r['retainedSerializedFields']==['backing'];assert '[UnityEngine.SerializeField] private object backing;'in(Path(result['report']).parent/r['candidate']).read_text()


@pytest.mark.parametrize('field_offset', [8, 12])
def test_reviewed_body_must_match_original_wasm_identity(tmp_path, field_offset):
    spec,args=fixture(tmp_path,field_offset=field_offset);spec.pop('methods');spec['typeIndices']=[0]
    body=tmp_path/'body.cs';body.write_text('return backing;')
    pin=dict(path=str(body),sha256=hashlib.sha256(body.read_bytes()).hexdigest())
    spec['reviewedMethods']=[dict(metadataMethodIndex=0,moduleSha256=spec['segments'][0]['sha256'],bodySha256='0'*64,body=pin,evidence=[pin])]
    with pytest.raises(ValueError,match='source body differs'):prepare(args(spec))


@pytest.mark.parametrize('invalid_pin', ['body', 'evidence'])
def test_complete_match_still_validates_review_pins(tmp_path, invalid_pin):
    spec, args = fixture(tmp_path)
    spec['typeIndices'] = [0]
    review = tmp_path / 'review.cs.txt'
    review.write_bytes(b'return null;')
    pin = dict(path=review.name, sha256=hashlib.sha256(review.read_bytes()).hexdigest())
    invalid = dict(pin, sha256='0'*64)
    spec['reviewedMethods'] = [dict(
        metadataMethodIndex=0, moduleSha256=spec['segments'][0]['sha256'],
        bodySha256=hashlib.sha256(bytes.fromhex('0020002802080b')).hexdigest(),
        body=invalid if invalid_pin == 'body' else pin,
        evidence=[invalid if invalid_pin == 'evidence' else pin],
    )]
    with pytest.raises(ValueError, match='Input fingerprint mismatch'):
        prepare(args(spec))


def test_compatibility_wrong_source_owner_rejected(tmp_path):
    spec,args=fixture(tmp_path);spec.pop('methods');spec['typeIndices']=[0]
    body=tmp_path/'wrong.cs';body.write_text('namespace Example { public class Other { private object backing; } }')
    spec['compatibilitySources']=[dict(typeIndex=0,path=str(body),sha256=hashlib.sha256(body.read_bytes()).hexdigest())]
    with pytest.raises(ValueError,match='source owner differs'):prepare(args(spec))


def test_extern_candidate_is_explicit_managed_gap_not_invalid_extern_body():
    code,missing=render_owner('public class A','Example','',[dict(metadataMethodIndex=7,signature='public static extern bool Available() { }')],{})
    assert 'extern'not in code and 'public static bool Available()'in code and missing==[7]and 'NotSupportedException'in code


def test_stripped_operator_pair_retains_named_method_without_inventing_companion():
    rows=[dict(metadataMethodIndex=1,signature='public static bool op_Equality(A a, A b) { }')]
    code,missing=render_owner('public struct A','','',rows,{})
    assert 'bool op_Equality(A a, A b)'in code and 'operator =='not in code and missing==[1]
    rows.append(dict(metadataMethodIndex=2,signature='public static bool op_Inequality(A a, A b) { }'))
    code,_=render_owner('public struct A','','',rows,{})
    assert 'operator =='in code and 'operator !='in code


def test_operator_and_conversion_keep_missing_behavior_explicit():
    rows=[dict(metadataMethodIndex=1,signature='public static A op_Implicit(int value) { }'),dict(metadataMethodIndex=2,signature='public static A op_Addition(A a, A b) { }')]
    code,missing=render_owner('public struct A','','',rows,{})
    assert 'implicit operator A(int value)'in code and 'A operator +(A a, A b)'in code and missing==[1,2]


def test_explicit_body_selection_retains_declarations_but_never_counts_unemitted_bodies(tmp_path):
    spec,args=fixture(tmp_path);spec.pop('methods');spec['typeIndices']=[0];spec['bodyMethodIndices']=[0]
    result=prepare(args(spec));r=json.loads(Path(result['report']).read_text())['owners'][0]
    assert r['emittedBodyMethodIndices']==[0]and r['missingMethods']==[1,2]and not r['allBodiesPresent']
    assert len(r['declaredMethods'])==3 and r['matchedMethods']==3


@pytest.mark.parametrize('value',[[True],[1,1],[999],{},None])
def test_invalid_platform_surfaces_rejected_without_writes(tmp_path,value):
    spec,args=fixture(tmp_path);spec.pop('methods');spec['typeIndices']=[0];spec['externalMethodSurfaces']=value
    with pytest.raises(ValueError):prepare(args(spec))
    assert not(tmp_path/'out').exists()


@pytest.mark.parametrize('value',[[True],[1,1],[999],{}])
def test_invalid_body_selection_is_not_silently_ignored(tmp_path,value):
    spec,args=fixture(tmp_path);spec.pop('methods');spec['typeIndices']=[0];spec['bodyMethodIndices']=value
    with pytest.raises(ValueError):prepare(args(spec))
