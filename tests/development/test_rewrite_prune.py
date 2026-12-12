import json
from pathlib import Path

import pytest

from grea.development.rewrite import prune
from grea.host.roslyn import resolve_toolchain
from grea.kernel.errors import DevelopmentError


@pytest.fixture
def project(tmp_path):
    try:
        dotnet = resolve_toolchain()['dotnet']
    except DevelopmentError:
        pytest.skip('.NET 8 provider is unavailable')
    root = tmp_path / 'Project'

    def put(name, content):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    main = '''using System;
namespace Sample;
interface IEntry { void Run(); }
class SceneRoot : UnityEngine.MonoBehaviour, IEntry {
    public void Run() { Live(); }
    void Awake() { Live(); }
    void OnApplicationFocus(bool focused) { Live(); }
    void Live() { Worked = new ConditionalPattern() is { VisibleThroughPattern: true }; Fired += EventHandler; }
    event Action Fired;
    void EventHandler() {}
    bool Worked { get; set; }
    [UnityEngine.SerializeField] private Stored retained;
    public Stored PublicData;
    [field: UnityEngine.SerializeField] private Stored SerializedAutoProperty { get; set; }
    public static void ViaEvent() {}
    void DeadMethod() {}
    int DeadProperty => 3;
    int deadField;
}
[Serializable] class Stored { private Payload payload; }
class Payload {}
class Detached {}
class AssetOnly {}
class Managed { public int ManagedData; }
class TypeNameOnly {}
class ConditionalPattern { public bool VisibleThroughPattern => true; }
class Reflected {
    static void Hit() {}
    public int JsonData;
    public static void DeadReflectionSibling() {}
}
class Secondary : UnityEngine.MonoBehaviour {
    void Awake() {}
    void TargetMessage() {}
    void CoroutineCallback() {}
}
class Boot {
    [UnityEngine.RuntimeInitializeOnLoadMethod] static void Init() {
        _ = Type.GetType("Sample." + "TypeNameOnly, Game");
        _ = typeof(Reflected).GetMethod("H" + "it", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static);
        _ = UnityEngine.JsonUtility.FromJson<Reflected>("{}");
        new Secondary().SendMessage("TargetMessage");
        new Secondary().Invoke("CoroutineCallback", 0);
        new Secondary().AddComponent("Sample.Detached");
    }
    #if UNITY_EDITOR
    static void ProfileMethod() { _ = typeof(EditorConditional); }
    #endif
}
class EditorConditional {}
[UnityEngine.Preserve] class Preserved { private void ProtectedByType() {} }
class XmlReflection { int fromLink; }
class Kept { public void ForExternalCaller() {} }
class FineGrained { public int KeepField; public int BadField; }
class AssetWithOverride : UnityEngine.MonoBehaviour { public override string ToString() => "Ω"; }
class SameFileDead {}
'''
    put('Assets/Game/SceneRoot.cs', main)
    put('Assets/Attached/FromScene.cs', 'class FromScene : UnityEngine.MonoBehaviour { void Awake() {} }\n')
    put('Assets/Attached/FromPrefab.cs', 'class FromPrefab : UnityEngine.MonoBehaviour { void Start() {} }\n')
    put('Assets/Attached/FromData.cs', 'class FromData : UnityEngine.Object {}\n')
    put('Assets/Attached/FromCustom.cs', 'class FromCustom : UnityEngine.Object {}\n')
    put('Assets/Attached/Override.cs', 'class Override : UnityEngine.MonoBehaviour { public override string ToString() => ""; }\n')
    for number, (source, asset) in enumerate(zip(('FromScene', 'FromPrefab', 'FromData', 'FromCustom', 'Override', '../Game/SceneRoot'),
                                                 ('Startup.unity', 'View.prefab', 'Settings.asset', 'Presenter.controller',
                                                  'AnOverride.prefab', 'WithEvent.anim')), 1):
        guid = f'{number:032x}'
        path = (root / 'Assets/Attached' / f'{source}.cs.meta').resolve()
        path.write_text(f'guid: {guid}\n')
        put('Assets/' + asset, f'%YAML 1.1\n--- !u!114 &1\n  m_Script: {{guid: {guid}, fileID: 11500000, type: 3}}\n'
            + ('  functionName: ViaEvent\n' if source == '../Game/SceneRoot' else ''))
    put('ProjectSettings/EditorBuildSettings.asset', '%YAML 1.1\n  m_Scenes:\n  - enabled: 1\n    path: Assets/Startup.unity\n')
    put('Assets/Managed.asset', '%YAML 1.1\n  type: {class: Managed, ns: Sample, asm: Game}\n')
    put('Assets/link.xml', '<linker><assembly fullname="Game"><type fullname="Sample.XmlReflection"/></assembly></linker>')
    put('Assets/Engine/Engine.cs', '''namespace UnityEngine {
    public class Object {}
    public class MonoBehaviour : Object {
        public void SendMessage(string value) {}
        public void Invoke(string value, float time) {}
        public void AddComponent(string value) {}
    }
    public sealed class SerializeField : System.Attribute {}
    public sealed class RuntimeInitializeOnLoadMethodAttribute : System.Attribute {}
    public sealed class PreserveAttribute : System.Attribute {}
    public static class JsonUtility { public static T FromJson<T>(string text) => default; }
}
namespace UnityEditor {
    public sealed class InitializeOnLoadAttribute : System.Attribute {}
}
''')
    put('Assets/Loose/Empty.asmdef', '{"name":"Loose"}')
    put('Assets/Loose/Empty.asmdef.meta', 'guid: 10000000000000000000000000000001\n')
    put('Assets/Loose/Unused.cs', 'namespace Unused { class NeverConstructed { void Unused() {} } }\n')
    put('Assets/Loose/Unused.cs.meta', 'guid: 10000000000000000000000000000002\n')
    put('Assets/Tools/Tools.asmdef', '{"name":"Tools", "includePlatforms":["Editor"], "references":["GUID:10000000000000000000000000000001"]}')
    put('Assets/Tools/Tools.cs', '[UnityEditor.InitializeOnLoad] class EditorBootstrap {}\nclass EditorOnly {}\n')
    put('Assets/Tests/Tests.asmdef', '{"name":"Tests", "optionalUnityReferences":["TestAssemblies"]}')
    put('Assets/Tests/Tests.cs', 'class TestOnly {}\n')
    sources = [p.relative_to(root).as_posix() for p in (root / 'Assets').rglob('*.cs')]
    entries = []
    for profile in ('Standalone', 'Editor'):
        editor = profile == 'Editor'
        rows = [dict(name='Game', sourceFiles=[p for p in sources if p.split('/')[1] not in {'Loose', 'Tools', 'Tests'}]),
                dict(name='Loose', sourceFiles=['Assets/Loose/Unused.cs'])]
        if editor:
            rows.extend([dict(name='Tools', sourceFiles=['Assets/Tools/Tools.cs'], projectReferences=['Game', 'Loose']),
                         dict(name='Tests', sourceFiles=['Assets/Tests/Tests.cs'])])
        for row in rows:
            row['defines'] = ['UNITY_EDITOR'] if editor else []
            row['languageVersion'] = '10.0'
        path = tmp_path / f'{profile}.json'
        path.write_text(json.dumps(dict(assemblies=rows)))
        entries.append(f'{profile}={path}')
    keep = tmp_path / 'keep.json'
    keep.write_text(json.dumps(dict(types=[dict(assembly='Game', name='Sample.Kept', members=True)],
                                    members=['Game|F:Sample.FineGrained.KeepField'], files=['Assets/Engine/Engine.cs'])))
    return root, entries, tmp_path / 'plan.json', dict(keep=keep, dotnet=dotnet)


def test_prune_roots_and_candidate(project):
    root, entries, report, options = project
    original = (root / 'Assets/Game/SceneRoot.cs').read_bytes()
    assert prune.rewrite(root, entries, report, **options)['status'] == 'ok'
    data = json.loads(report.read_bytes())
    removed = {row['id'] for row in data['analysis']['removed']}
    assert {'Game|M:Sample.SceneRoot.DeadMethod', 'Game|P:Sample.SceneRoot.DeadProperty',
            'Game|F:Sample.SceneRoot.deadField', 'Game|T:Sample.SameFileDead',
            'Game|M:Sample.Reflected.DeadReflectionSibling', 'Game|F:Sample.FineGrained.BadField'} <= removed
    for name in ('Awake', 'OnApplicationFocus', 'ViaEvent', 'EventHandler', 'PublicData', 'SerializedAutoProperty', 'retained', 'payload',
                 'Payload', 'TypeNameOnly', 'VisibleThroughPattern', 'FromScene', 'FromPrefab', 'FromData', 'FromCustom', 'ManagedData', 'Hit', 'JsonData',
                 'TargetMessage', 'CoroutineCallback', 'Detached', 'EditorConditional', 'Preserved', 'fromLink',
                 'ForExternalCaller', 'KeepField', 'EditorOnly', 'TestOnly'):
        assert not any(name == identity.split(':', 1)[-1].split('.')[-1].split('(')[0] for identity in removed), name
    assert (root / 'Assets/Game/SceneRoot.cs').read_bytes() == original
    assert prune.rewrite(root, entries, report, apply=True, **options)['published']
    data = json.loads(report.read_bytes())
    assert all(check['passed'] and not check['errors'] for check in data['compilation'].values())
    assert not (root / 'Assets/Loose/Empty.asmdef.meta').exists()
    assert not (root / 'Assets/Loose/Unused.cs').exists()
    assert not json.loads((root / 'Assets/Tools/Tools.asmdef').read_bytes())['references']
    assert (root / 'Assets/Attached/FromScene.cs.meta').read_text() == 'guid: ' + '0' * 31 + '1\n'
    assert b'DeadMethod' not in (root / 'Assets/Game/SceneRoot.cs').read_bytes()


def test_prune_no_publication_on_compile_failure(project, monkeypatch):
    root, entries, report, options = project
    assert prune.rewrite(root, entries, report, **options)['status'] == 'ok'
    original = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
    import shutil

    real_compile = prune.rename_compile.compile_profile

    def broken_editor(profile, work, target, overlay, moved, chain, *, deleted):
        if work.name == 'Editor':
            broken_overlay = work.parent / 'broken'
            shutil.copytree(overlay, broken_overlay)
            candidate = broken_overlay / 'Assets/Game/SceneRoot.cs'
            candidate.write_bytes(b'#error Expected compile failure\n' + candidate.read_bytes())
            overlay = broken_overlay
        return real_compile(profile, work, target, overlay, moved, chain, deleted=deleted)

    monkeypatch.setattr(prune.rename_compile, 'compile_profile', broken_editor)
    result = prune.rewrite(root, entries, report, apply=True, **options)
    assert result['status'] == 'failed' and not result['published']
    receipt = json.loads(report.read_bytes())
    assert receipt['rolledBack'] and receipt['compilation']['Standalone']['passed']
    assert receipt['compilation']['Editor']['errors'] == 1
    assert {path: path.read_bytes() for path in root.rglob('*') if path.is_file()} == original


def test_prune_restores_deleted_source_on_publication_failure(tmp_path, monkeypatch):
    project = tmp_path / 'project'
    project.mkdir()
    overlay = tmp_path / 'overlay'
    overlay.mkdir()
    for filename in ('A.cs', 'B.cs'):
        (project / filename).write_text(filename)
        (overlay / filename).write_text('replacement')
    entries = [dict(path='A.cs', beforeSha256=prune._sha256(project / 'A.cs'), afterSha256=None),
               dict(path='B.cs', beforeSha256=prune._sha256(project / 'B.cs'), afterSha256=prune._sha256(overlay / 'B.cs'))]
    original = prune._replace_file

    def replace_file(path, replacement):
        if path.name == 'B.cs':
            raise OSError('publication failed')
        original(path, replacement)

    monkeypatch.setattr(prune, '_replace_file', replace_file)
    with pytest.raises(OSError, match='publication failed'):
        prune._publish(project, overlay, entries, tmp_path / 'work')
    assert (project / 'A.cs').read_text() == 'A.cs'
    assert (project / 'B.cs').read_text() == 'B.cs'
