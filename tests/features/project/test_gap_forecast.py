import json
from pathlib import Path

import pytest

from dotnet_sdk import describe, run_compiler
from grea.kernel.io import write_json

ENGINE = '''namespace UnityEngine { public class MonoBehaviour {} }'''
GAME = '''
namespace Grea.Recovery { public static class GreaGap { public static void Unrecovered(int g, string r) { throw new System.Exception(r); } } }
namespace Game {
[System.Serializable] public class Stats { public int hp; public Stats() { Grea.Recovery.GreaGap.Unrecovered(0, "root: load gap"); } }
public class Hero : UnityEngine.MonoBehaviour {
    public Stats stats;
    void Start() { Helper.Deep(); }
    void Update() { Tick(); }
    void Tick() { Grea.Recovery.GreaGap.Unrecovered(1, "root: frame gap"); }
}
public static class Helper {
    public static void Deep() { Shape s = new Circle(); s.Area(); }
    public static void Unused() { throw new System.NotSupportedException("GREA unrecovered source method 7"); }
}
public abstract class Shape { public abstract int Area(); }
public class Circle : Shape { public override int Area() { throw new System.NotSupportedException("GREA unrecovered source method 9"); } }
public class Square : Shape { public override int Area() { Grea.Recovery.GreaGap.Unrecovered(2, "root: never instantiated"); return 0; } }
}
'''


def compile_library(toolchain, name, source, out, references=()):
    refs = sorted((Path(toolchain['sdkRoot']).parents[1]/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net8.0'))
    if not refs:
        pytest.skip('.NET 8 reference assemblies unavailable')
    src = out/(name + '.cs')
    src.write_text(source)
    args = [toolchain['dotnet'], toolchain['compiler'], '-nologo', '-target:library', '-nostdlib', '-out:' + str(out/(name + '.dll'))]
    args += ['-r:' + str(p) for p in refs[-1].glob('*.dll')] + ['-r:' + str(r) for r in references] + [str(src)]
    done = run_compiler(args)
    assert done.returncode == 0, describe(done)
    return out/(name + '.dll')


def test_forecast_places_each_reached_gap_in_its_phase(tmp_path):
    from grea.development.csharp import _resolve_toolchain
    from grea.features.project.gap_forecast import forecast
    try:
        toolchain = _resolve_toolchain()
    except Exception:
        pytest.skip('.NET 8 SDK unavailable')
    project = tmp_path/'project'
    assemblies = project/'Library/ScriptAssemblies'
    assemblies.mkdir(parents=True)
    engine = compile_library(toolchain, 'Engine', ENGINE, tmp_path)
    compile_library(toolchain, 'Game', GAME, assemblies, [engine])
    script = project/'Assets/Game/Scripts/Game/Game/Hero.cs'
    script.parent.mkdir(parents=True)
    script.write_text('// recovered')
    Path(str(script) + '.meta').write_text('guid: ' + 'a'*32 + '\n')
    (project/'Assets/Hero.prefab').write_text('%YAML 1.1\n  m_Script: {fileID: 11500000, guid: ' + 'a'*32 + ', type: 3}\n')
    write_json(project/'Analysis/Readback/unity-source-assembly.json',
               dict(operation='assemble-unity-sources', assemblies={'Game': {}}, scriptsRoot='Assets/Game/Scripts'))
    focus = tmp_path/'focus.json'
    focus.write_text(json.dumps([dict(label='entry', type='Game.Helper', method='Deep')]))
    summary = forecast(project, tmp_path/'out', focus)
    report = json.loads(Path(summary['report']).read_text())
    gaps = {g['type'] + '.' + g['method']: g for g in report['gaps']}
    assert summary['rootTypes'] == 1 and set(gaps['Game.Stats..ctor']['reached']) == {'load'}
    assert gaps['Game.Stats..ctor']['reasons'] == ['load gap']
    assert set(gaps['Game.Hero.Tick']['reached']) == {'frame'}
    circle = gaps['Game.Circle.Area']
    assert circle['kind'] == 'unrestored' and {'lifecycle', 'focus:entry'} <= set(circle['reached'])
    assert circle['reached']['lifecycle']['path'][-1] == 'Game:Game.Circle.Area/0' and 'blockedBy' not in circle['reached']['lifecycle']
    assert gaps['Game.Square.Area']['reached'] == {} and gaps['Game.Helper.Unused']['reached'] == {}   # never instantiated / never called
    assert not any(name.startswith('Grea.Recovery.') for name in gaps)
    near = json.loads(Path(summary['near']).read_text())
    assert [r['method'] for r in near['frame']] == ['Game.Hero.Tick']


def test_forecast_requires_an_imported_assembled_project(tmp_path):
    from grea.features.project.gap_forecast import forecast
    project = tmp_path/'project'
    write_json(project/'Analysis/Readback/unity-source-assembly.json',
               dict(operation='assemble-unity-sources', assemblies={'Game': {}}, scriptsRoot='Assets/Game/Scripts'))
    with pytest.raises(ValueError, match='Import the project in Unity first'):
        forecast(project, tmp_path/'out')
    write_json(project/'Analysis/Readback/unity-source-assembly.json', dict(operation='assemble-unity-runtime'))
    with pytest.raises(ValueError, match='assemble-unity-sources project is required'):
        forecast(project, tmp_path/'out2')
