import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from grea.kernel.io import sha
from grea.recovery.code.wasm.provider_member_overlay import prepare


def test_partial_donor_preserves_existing_implementation(tmp_path):
    roots = sorted(Path('/Applications/Unity/Hub/Editor').glob('*/Unity.app'))
    editor = Path(os.environ.get('UNITY_EDITOR_PATH', roots[-1] if roots else 'Unity.app'))
    mono = editor/'Contents/Resources/Scripting/MonoBleedingEdge/bin'
    if not (mono/'mcs').is_file():
        pytest.skip('Unity Mono compiler unavailable')
    before = ('public sealed class A { public static int Existing(){return 41;} '
              'public static int Read(int n){throw new System.NotSupportedException("Declaration closure: this member is outside the recovered scope");}}')
    donor = ('public sealed class A { public static int Extra(int n){return n*2;} '
             'public static int Read(int n){ if(n<0) return -1; return Extra(n); } }')
    def compile_at(key, code):
        folder = tmp_path/key
        folder.mkdir()
        src, dll = folder/'A.cs', folder/'External.dll'
        src.write_text(code)
        subprocess.run([mono/'mcs','-target:library','-out:'+str(dll),src],check=True)
        return dict(path=str(dll),sha256=sha(dll.read_bytes()))
    original, candidate = compile_at('old',before), compile_at('donor',donor)
    rows = [dict(action='replace-declaration',signature='System.Int32 A::Read(System.Int32)'),
            dict(action='add',signature='System.Int32 A::Extra(System.Int32)')]
    def run(name, selected, original=original, candidate=candidate):
        spec = dict(schemaVersion=1,assembly=original,donor=candidate,methods=selected)
        path = tmp_path/(name+'.json')
        path.write_text(json.dumps(spec))
        return prepare(SimpleNamespace(manifest=path,expected_manifest=sha(path.read_bytes()),unity_editor=editor,output=tmp_path/name))
    result = run('complete',rows)
    target = Path(result['report']).parent
    check = target/'Check.cs'
    check.write_text('class Check { static int Main(){return A.Existing()==41 && A.Read(3)==6 && A.Read(-1)==-1 ? 0:1;}}')
    subprocess.run([mono/'mcs','-r:'+str(target/'External.dll'),'-out:'+str(target/'Check.exe'),check],check=True)
    subprocess.run([mono/'mono',target/'Check.exe'],check=True)
    assert sha(Path(original['path']).read_bytes())==original['sha256']
    with pytest.raises(ValueError):
        run('absent-callee',rows[:1])
    with pytest.raises(ValueError,match='Existing member'):
        run('overwrite',rows,dict(path=str(target/'External.dll'),sha256=sha((target/'External.dll').read_bytes())))
    assert not (tmp_path/'absent-callee').exists() and not (tmp_path/'overwrite').exists()
