from copy import deepcopy
from pathlib import Path

import pytest

from grea.kernel.io import write_json
from grea.recovery.code.wasm.corpus_replay import hash_file, hash_value
from grea.recovery.unity.unity_project_runtime import add_sources, compare_bindings
from grea.recovery.unity.unity_replay_sources import replay_inputs


def test_closed_replay_can_move_and_rejects_changed_compiler_declarations(tmp_path):
    kit, replay = tmp_path/'kit', tmp_path/'replay'
    def pinned(path, value):
        write_json(path, value)
        return dict(path=path.name, sha256=hash_file(path))
    metadata = '1'*64
    source = pinned(kit/'source.json', {'metadata': {'sha256':metadata}})
    scope = {'assemblies':['UI.Runtime']}
    export = pinned(kit/'export.json', dict(sourceRequest=source,scope=scope))
    inputs = pinned(kit/'inputs.json', dict(exportRequest=export))
    candidate = 'Candidates/UI.Runtime/Panel.cs'
    generated = 'DeclarationClosure/UI_Runtime/Widget.cs'
    for path in (replay/'Corpus'/candidate, replay/'Compilation'/generated):
        path.parent.mkdir(parents=True)
        path.write_text('class ' + path.stem + ' {}')
    corpus = {candidate: hash_file(replay/'Corpus'/candidate)}
    logical = {'Corpus/'+candidate:corpus[candidate], generated:hash_file(replay/'Compilation'/generated)}
    report = pinned(replay/'replay.json',dict(status='ok',remainingErrors=0,missingAssemblies=[],
                    inputSha256=inputs['sha256'],scopeIdentity=hash_value([metadata,scope]),candidatesSha256=hash_value(corpus),
                    compileSources={'portableSha256':hash_value(sorted(logical.items()))},binaries=[{'name':'UI.Runtime'}]))
    spec = dict(replay=dict(report,path='replay/'+report['path']),inputs=dict(inputs,path='kit/'+inputs['path']))
    groups = replay_inputs(tmp_path,spec)[-2]
    assert [row[0].as_posix() for row in groups['UI.Runtime']] == ['Panel.cs','DeclarationClosure/Widget.cs']
    (replay/'Compilation'/generated).write_text('class Different {}')
    with pytest.raises(ValueError,match='Compiler source closure differs'):
        replay_inputs(tmp_path, spec)


def test_component_projection_preserves_other_declarations_and_original_meta(tmp_path):
    project = tmp_path/'project'
    folder = 'Assets/Scripts/Assembly-CSharp'
    root = project/folder
    root.mkdir(parents=True)
    sources = []
    known = {}
    bound = folder+'/View.cs'
    for name in ('View.cs','Existing.cs'):
        p = root/name
        p.write_text('class ' + p.stem + ' {}')
        Path(str(p)+'.meta').write_text('guid: ' + ('1' if name == 'View.cs' else '2')*32 + '\n')
        known[folder+'/'+name] = hash_file(p)
        src = tmp_path/name
        src.write_text('class ' + p.stem + ' { void Start() {} }')
        sources.append((Path(name),src,hash_file(src)))
    spec = dict(sourceRoots={'Assembly-CSharp':folder},bindings=[dict(path=bound,type='View',methods=['Start'])])
    jobs, scripts, retained = add_sources(project,spec,known,{'Assembly-CSharp':sources},[])
    assert not jobs and scripts[0]['guid'] == '1'*32 and retained == [folder+'/Existing.cs']
    assert hash_file(root/'Existing.cs') == known[retained[0]]
    assert (root/'View.cs').read_bytes() == (tmp_path/'View.cs').read_bytes()
    with pytest.raises(ValueError,match='not an original generated declaration'):
        add_sources(project,spec,known,{'Assembly-CSharp':sources},[])


def observation():
    script = dict(path='Assets/Scripts/View.cs',type='UI.View',assembly='Assembly-CSharp',guid='1'*32)
    request = [dict(script,methods=['Start'])]
    record = dict(version='test',scenes=[dict(guid='2'*32,path='Assets/Scene.unity',enabled=True)],
                  scripts=[dict(script,localId=11500000,methods=[])],instances=[
                      dict(scene='2'*32,identity='object-7',script=script['path'],
                           fields=[dict(path='target',type='PPtr',value='object-4')])])
    actual = deepcopy(record)
    actual['scripts'][0]['methods'].append('Start')
    actual['instances'][0]['fields'].append(dict(path='added',type='bool',value='0'))
    return record, actual, request


def test_native_verification_accepts_new_fields_and_requires_original_values():
    before, after, request = observation()
    assert compare_bindings(before,after,request,'test')['preservedProperties'] == 1
    after['instances'][0]['fields'][0]['value'] = 'object-5'
    with pytest.raises(ValueError,match='Serialized field or object reference changed'):
        compare_bindings(before,after,request,'test')


@pytest.mark.parametrize('changed', ('scene','script','instance','method'))
def test_native_verification_rejects_binding_drift(changed):
    before, after, request = observation()
    if changed == 'scene':
        after['scenes'][0]['enabled'] = False
    elif changed == 'script':
        after['scripts'][0]['localId'] += 1
    elif changed == 'instance':
        after['instances'][0]['identity'] = 'object-8'
    else:
        after['scripts'][0]['methods'] = []
    with pytest.raises(ValueError):
        compare_bindings(before,after,request,'test')


def test_compiler_closure_resolves_to_existing_qualified_script_only(tmp_path):
    group = 'Assembly-CSharp'
    folder = 'Assets/Scripts/' + group
    root = tmp_path/'project'/folder
    (root/'Views').mkdir(parents=True)
    (root/'Views/Panel.cs').write_text('namespace Views { class Panel {} }')
    (root/'Entry.cs').write_text('class Entry {}')
    (root/'Entry.cs.meta').write_text('guid: ' + '1'*32 + '\n')
    known = {folder+'/'+f:hash_file(root/f) for f in ('Views/Panel.cs','Entry.cs')}
    recovered = tmp_path/'Entry.cs'
    recovered.write_text('class Entry { void Start() {} }')
    closure = tmp_path/'closure.cs'
    closure.write_text('namespace Other { class Panel {} }')
    items = [(Path('Entry.cs'), recovered, hash_file(recovered)),
             (Path('DeclarationClosure/Views.Panel.cs'), closure, hash_file(closure)),
             (Path('DeclarationClosure/Other.Panel.cs'), closure, hash_file(closure))]
    spec = dict(sourceRoots={group:folder},bindings=[dict(path=folder+'/Entry.cs',type='Entry',methods=['Start'])])
    _, _, retained = add_sources(tmp_path/'project',spec,known,{group:items},[])
    assert retained == [folder+'/Views/Panel.cs']
    assert not (root/'DeclarationClosure/Views.Panel.cs').exists()
    assert (root/'DeclarationClosure/Other.Panel.cs').read_bytes() == closure.read_bytes()


def test_known_scripts_accepts_the_batch_ledger_of_an_all_scope_conversion(tmp_path):
    from grea.recovery.unity.unity_project_runtime import known_scripts
    project, metadata, archive, bundle = tmp_path/'project', 'a'*64, 'b'*64, 'c'*64
    ledger = project/'Analysis/Ledger/all-inputs.json'
    write_json(ledger, dict(schemaVersion=1, files=[dict(sha256=archive), dict(sha256=bundle)]))
    instance = dict(schemaEvidence=dict(provenance=dict(resourceSha256=bundle, declarationId=metadata+'/7')))
    write_json(project/'Analysis/Code/unity-code-model.json', dict(sourceSha256=hash_file(ledger), classes=[dict(instances=[instance])]))
    write_json(project/'Analysis/Code/unity-code-quarantine.json', dict(schemaApplied=[]))
    write_json(project/'Analysis/unity-field-scripts.json', dict(generatedHashes={'Assets/Scripts/A/View.cs': 'd'*64}))
    write_json(project/'Analysis/Mappings/unity-relocation.json', dict(moves=[dict(source='Assets/Scripts/A/View.cs', target='Assets/Game/Scripts/A/View.cs')]))
    assert known_scripts(project, archive, metadata) == {'Assets/Game/Scripts/A/View.cs': 'd'*64}
    with pytest.raises(ValueError, match='does not list the project source'):
        known_scripts(project, 'e'*64, metadata)
    write_json(ledger, dict(schemaVersion=1, files=[dict(sha256=archive)]))   # the ledger no longer matches the model
    with pytest.raises(ValueError, match='different Unity source'):
        known_scripts(project, archive, metadata)
