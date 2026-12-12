import json

from grea.development.rewrite import assemblies

S = 'Assets/Game/Scripts/'


def put(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def asmdef(root, rel, name, references=(), guid=None, **extra):
    put(root, rel, json.dumps(dict(name=name, references=list(references), **extra)))
    if guid:
        put(root, rel + '.meta', f'fileFormatVersion: 2\nguid: {guid}\n')


def test_layered_project_passes(tmp_path):
    asmdef(tmp_path, S + 'Domain/Game.Domain.asmdef', 'Game.Domain', noEngineReferences=True, guid='a' * 32)
    asmdef(tmp_path, S + 'Gameplay/Game.Gameplay.asmdef', 'Game.Gameplay', ['GUID:' + 'a' * 32], guid='b' * 32)
    asmdef(tmp_path, S + 'Presentation/Game.Presentation.asmdef', 'Game.Presentation', ['Game.Gameplay', 'Game.Domain', 'UnityEngine.UI'])
    put(tmp_path, S + 'Domain/Rules/Score.cs', 'namespace Game { public static class Score { } }')
    put(tmp_path, S + 'Presentation/Board/BoardView.cs', 'using UnityEngine;\nclass BoardView : MonoBehaviour { }')
    found, graph = assemblies.problems(tmp_path)
    assert found == []
    assert [a['name'] for a in graph['assemblies']] == ['Game.Domain', 'Game.Gameplay', 'Game.Presentation']
    assert graph['assemblies'][1]['references'] == ['Game.Domain']  # GUID reference resolved


def test_cycles_engine_use_dangling_and_transition_asmrefs_are_reported(tmp_path):
    asmdef(tmp_path, S + 'Domain/Game.Domain.asmdef', 'Game.Domain', ['Game.Gameplay'], noEngineReferences=True)
    asmdef(tmp_path, S + 'Gameplay/Game.Gameplay.asmdef', 'Game.Gameplay', ['Game.Domain'])
    put(tmp_path, S + 'Domain/Rules/Timer.cs', 'using UnityEngine;\nclass Timer { float t = Time.time; }')
    put(tmp_path, S + 'Presentation/Board/Old.asmref', json.dumps(dict(reference='Game.Gameplay')))
    put(tmp_path, S + 'Services/Audio/Gone.asmref', json.dumps(dict(reference='Removed.Assembly')))
    found, graph = assemblies.problems(tmp_path)
    assert graph['cycles'] and graph['unityInNoEngineAssemblies'] == [S + 'Domain/Rules/Timer.cs']
    assert graph['danglingAsmrefs'] == [S + 'Services/Audio/Gone.asmref']
    assert graph['transitionAsmrefs'] == [S + 'Presentation/Board/Old.asmref']
    assert len(found) == 4


def test_removal_reports_every_kind_of_legacy_residue(tmp_path):
    from grea.development.rewrite.measure import legacy_residue
    put(tmp_path, S + 'SourcePackage/Engine/Node.cs', 'class Node {}')
    put(tmp_path, S + 'Gameplay/Shop/ShopFlow.cs', 'class ShopFlow { object x = SourceServices.Current; }')
    put(tmp_path, S + 'Presentation/Components/NativeMethodForwards.cs', 'class F {}')
    found = legacy_residue(tmp_path)
    assert len(found) == 3 and 'SourcePackage' in found[0] and 'ShopFlow.cs' in found[1] and 'NativeMethodForwards.cs' in found[2]
    for rel in ('SourcePackage/Engine/Node.cs', 'Gameplay/Shop/ShopFlow.cs', 'Presentation/Components/NativeMethodForwards.cs'):
        (tmp_path / S / rel).unlink()
    assert legacy_residue(tmp_path) == []
