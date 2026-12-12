"""Project an original integer import into a Unity screen query on both Player targets."""
import json
from pathlib import Path
import subprocess

import pytest

from grea.host.provider_tools import node_executable
from grea.kernel.io import sha
from grea.recovery.code.wasm import host_imports
from recovery.code.wasm.test_host_imports import extern_fixture, SOURCE


SCREEN = dict(query='Device.snapshot', height='h', safeArea='safe', top='upper', bottom='lower')
LINK = dict(frameworkModule='engine.js', importTable='entries', screenInfo=SCREEN)
QUERY = ('var s=Device.snapshot(), r=s.safe, h=s.h; '
         'var lower=r!=null?r.lower:0, upper=null!=r?r.upper:0; '
         'return (upper!==0 || lower!=h) ? 7 : 3')


def prepare(root, body=QUERY, *, rewrite=lambda s:s, op='0010000f0b', result=b'int', link=LINK):
    script = rewrite(SOURCE.replace('return Shell.API.flag()', body))
    req, _ = extern_fixture(root, bytes.fromhex(op), result, script, link, dict(platform='unity-screen-geometry'))
    return host_imports.prepare(req('out'))


@pytest.mark.parametrize('body', [
    QUERY.replace('s.h', 's.width'),
    QUERY.replace('return (', 'notify();return ('),
    QUERY.replace('return (', 'r.lower=2;return ('),
    QUERY.replace('var lower=', 'var other=Device.snapshot(),lower='),
    QUERY.replace('var s=Device.snapshot()', 'var s=true ? Device.snapshot() : null'),
    QUERY.replace('(upper!==0 || lower!=h) ? 7 : 3', '7'),
])
def test_unproved_snapshot_or_extra_effects_do_not_emit(tmp_path, body):
    with pytest.raises(ValueError,match='Cannot bind source JavaScript'):
        prepare(tmp_path, body)
    assert not (tmp_path/'out').exists()


def test_shadowed_host_and_wrong_return_abi_do_not_emit(tmp_path):
    for label, kwargs, error in [
        ('shadow', dict(rewrite=lambda s:s.replace('function engine(){', 'function engine(){ var Device={};')), 'Shadowed'),
        ('destructure', dict(rewrite=lambda s:s.replace('function engine(){', 'function engine(){ const {api:Device}=Shell;')), 'Shadowed'),
        ('class', dict(rewrite=lambda s:s.replace('function engine(){', 'function engine(){ class Device{}')), 'Shadowed'),
        ('parameter', dict(rewrite=lambda s:s.replace('function engine(){', 'function engine({Device}={}){')), 'Shadowed'),
        ('bool', dict(result=b'bool'), 'instruction sequence'),
        ('extra', dict(op='00100041016a0f0b'), 'instruction sequence'),
    ]:
        root=tmp_path/label
        root.mkdir()
        with pytest.raises(ValueError,match=error):
            prepare(root, **kwargs)


def test_generated_screen_predicate_matches_synthetic_source_on_different_safe_areas(tmp_path):
    result=prepare(tmp_path)
    report=json.loads(Path(result['report']).read_bytes())
    out=tmp_path/'out'
    support,=report['supportSources']
    src=out/support['path']
    assert sha(src.read_bytes())==support['sha256']
    cls='Grea.Recovery.'+src.stem
    assert (out/'0.cs.txt').read_text()=='return global::'+cls+'.Read();'
    # Evaluate only this synthetic comparison fixture. Coordinates here are distances from the top.
    areas=[(0,0,100,120), (0,10,100,120), (0,0,100,103), (0,10,100,103), (12,0,90,120), None]
    inputs=[dict(h=120, safe=dict(left=a[0],upper=a[1],right=a[2],lower=a[3]) if a else None) for a in areas]
    original=SOURCE.replace('return Shell.API.flag()', QUERY)
    runner="""const vm=require('vm');const s={Shell:{},Runtime:{},Module:{instantiateWasm(i){s.fn=i.host.f;}}};
    s.define=(name,cb)=>cb(null,{},{}); vm.runInNewContext(SOURCE,s);
    process.stdout.write(JSON.stringify(INPUTS.map(v=>{s.Device={snapshot:()=>v};return s.fn()})));"""
    run=subprocess.run([node_executable(),'-e',runner.replace('SOURCE',json.dumps(original)).replace('INPUTS',json.dumps(inputs))],
                       capture_output=True,text=True,timeout=15,check=True)
    expected=json.loads(run.stdout)
    assert expected==[3,7,7,7,3,7]
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'))
    refs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'))
    runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not compilers or not refs or not runtimes:
        pytest.skip('Unity .NET compiler and runtime unavailable')
    probe=['namespace UnityEngine { public struct Rect { public float xMin,xMax,yMin,yMax; }',
           'public static class Screen { public static int height; public static Rect safeArea; } }',
           'class Probe { public static int Main(){ UnityEngine.Screen.height=120;']
    for i,(area,wanted) in enumerate(zip(areas,expected)):
        if area:
            left,top,right,bottom=area
            probe.append(f'UnityEngine.Screen.safeArea=new UnityEngine.Rect {{xMin={left},xMax={right},yMin={120-bottom},yMax={120-top}}};')
            call=cls+'.Read()'
        else:
            call=cls+'.Evaluate(120,null)'
        probe.append(f'if ({call}!={wanted}) return {i+1};')
    probe.append('return 0; }}')
    entry=tmp_path/'Probe.cs'
    entry.write_text('\n'.join(probe))
    dll=tmp_path/'Probe.dll'
    subprocess.run([sdk/'dotnet',compilers[-1],'-nologo','-target:exe','-out:'+str(dll),
                    *['-r:'+str(p) for p in refs[-1].glob('*.dll')],src,entry],check=True,timeout=60)
    dll.with_suffix('.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(tfm=refs[-1].name,
        framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    subprocess.run([sdk/'dotnet',dll],check=True,timeout=15)
