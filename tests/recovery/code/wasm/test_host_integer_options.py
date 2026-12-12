import json
from pathlib import Path
import subprocess

import pytest

from grea.host.provider_tools import node_executable
from grea.recovery.code.wasm import host_imports
from recovery.code.wasm.test_host_imports import extern_fixture


CONFIG = '''define("options",function(require,module,exports){var settings={value:7};World.Options=settings;});
define("engine",function(require,module,exports){function engine(){
    function getter(){var v=3,o=World.Options;return o&&(v=o.value),v}
    var entries={f:getter};function run(){var imports={host:entries};Module.instantiateWasm(imports,null)}run();
}engine();});'''
LINK = dict(initializerModule='options',frameworkModule='engine',importTable='entries',optionsObject='World.Options')
TARGET = dict(platform='unity-integer-options')


@pytest.mark.parametrize('expression',['var v=3,o=World.Options;return o&&(v=o.value),v','var o=World.Options;return o?o.value:3'])
def test_javascript_and_target_configurations(tmp_path,expression):
    source=CONFIG.replace('var v=3,o=World.Options;return o&&(v=o.value),v',expression)
    build,_=extern_fixture(tmp_path,bytes.fromhex('0010000f0b'),b'int',source,LINK,TARGET)
    result=host_imports.prepare(build('bound'))
    folder=Path(result['report']).parent
    report=json.loads(Path(result['report']).read_bytes())
    linkage=json.loads((folder/report['linkage']['path']).read_bytes())
    entry,=linkage['imports']
    assert entry['option']['field']=='value' and entry['option']['initial']==7 and entry['option']['absent']==3
    assert (folder/'0.cs.txt').read_text().endswith('.Read0();')
    assert 'Evaluate("value", 3)' in (folder/report['supportSources'][0]['path']).read_text()
    jslib,=report['targetAssets']
    script='''const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict');
const world=vm.createContext({}),evaluate=s=>vm.runInContext(s,world);
evaluate('var World={}, fn, Module={instantiateWasm:i=>{fn=i.host.f}},define=(id,setup)=>setup(null,{},{})');
evaluate(fs.readFileSync(process.argv[1],'utf8'));
const projected=evaluate(fs.readFileSync(process.argv[2],'utf8'));
evaluate('var LibraryManager={library:{}},mergeInto=Object.assign');evaluate(fs.readFileSync(process.argv[3],'utf8'));
const target=Object.values(world.LibraryManager.library)[0];
for (const option of [{value:7},null,{}, {value:4294967297},{value:'-5.9'},{value:false}]) {
    world.World.Options=option;
    assert.equal(projected['host.f'](),world.fn()|0);assert.equal(target(),world.fn()|0);
}
world.World=undefined;assert.equal(projected['host.f'](),7);assert.equal(target(),7);
'''
    subprocess.run([node_executable(),'-e',script,str(tmp_path/'game.js'),folder/'host.js',folder/jslib['path']],check=True)


@pytest.mark.parametrize(('old','new'),[
    ('value:7','value:7,value:6'),('World.Options=settings;', 'if(flag)World.Options=settings;'),
    (';World.Options=settings;', ';adjust(settings);World.Options=settings;'),
    ('var v=3,o=World.Options','var v=3,o=World.Other'),('v=o.value','v=o.value+1'),
    ('function engine(){','function engine(World){'),
])
def test_ambiguous_initial_state_or_reader_is_rejected(tmp_path,old,new):
    build,_=extern_fixture(tmp_path,bytes.fromhex('0010000f0b'),b'int',CONFIG.replace(old,new),LINK,TARGET)
    with pytest.raises(ValueError,match='Cannot bind source JavaScript'):
        host_imports.prepare(build('rejected'))
    assert not (tmp_path/'rejected').exists()
