"""Complete-host conversion must retain state and reject missing semantic proof."""
import copy
import json
from pathlib import Path
import pytest
from grea.recovery.code.js.code_graph import facts
from grea.recovery.code.js.code_host_inference import infer
from grea.recovery.code.js.code_modules import prepare
from grea.recovery.io import sha
from grea.recovery.sources.compiled import ParseError

SOURCE = b'''var Picker=(function(){function e(seed){this.seed=1;this.seed=seed;}
return e.prototype.step=function(){this.seed=(this.seed*3+1)%19;return this.seed;},
e.prototype.pick=function(map){for(var keys=Array.from(map.keys()).sort(function(a,b){return a-b;}),sum=0,i=0;i<keys.length;i++){sum+=map.get(keys[i]);}return sum+this.step();},e;})();'''


def setup(tmp_path, raw=SOURCE):
    source=tmp_path/'source.js';source.write_bytes(raw);g=facts(source);c=g['classes'][0]
    request=dict(schemaVersion=1,sourceSha256=sha(raw),namespace='Test.Recovered',callDomain='finite typed inputs',hosts=[dict(classId=c['id'],classSha256=c['sourceSha256'],targetClass='Picker',constructorParameters=['Number'],methodHints={'pick':{'parameters':['Map<Number,Number>']}})])
    return source,request


def prepared(tmp_path, source, contract):
    path=tmp_path/'contract.json';path.write_text(json.dumps(contract));return prepare(source,path)


def test_infers_state_calls_locals_and_source_constructor(tmp_path):
    source,request=setup(tmp_path);r=infer(source,request)
    assert r['status']=='inferred',r['diagnostics']
    contract=r['contract'];module=contract['modules'][0]
    assert module['fields']=={'seed':'Number'}
    assert all(m['returns']=='Number' for m in module['methods'])
    p=prepared(tmp_path,source,contract);cs=p['files']['Assets/Game/Scripts/Domain/Recovered/Picker.cs'].decode()
    assert 'this.seed = 1d;' in cs and 'this.seed = seed;' in cs
    assert '.RequireValue()' in cs and '.Keys()' in cs and 'this.step()' in cs
    assert 'int i = 0;\nfor (;' in cs
    assert p['report']['originalConstructorRecovered']
    assert len(p['report']['constructors'])==1
    ctor=facts(source,selected=[module['methods'][0]['id']])['constructors'][0]
    span=ctor['sourceBytes'];assert sha(source.read_bytes()[span['start']:span['end']])==ctor['sourceSha256']


@pytest.mark.parametrize('change', ['missing_method','wrong_ctor','missing_ctor','unknown_call','changed_source'])
def test_closed_host_rejects_invalid_or_incomplete_proof(tmp_path,change):
    source,request=setup(tmp_path);contract=infer(source,request)['contract'];m=contract['modules'][0]
    if change=='missing_method':m['methods']=m['methods'][:1]
    if change=='wrong_ctor':m['constructor']['sha256']='0'*64
    if change=='missing_ctor':del m['constructor']
    if change=='unknown_call':m['methods'][0]['name']='pick' # ambiguous target name
    if change=='changed_source':source.write_bytes(SOURCE+b' ')
    with pytest.raises(ParseError):prepared(tmp_path,source,contract)


@pytest.mark.parametrize('mutation', ['keys[0]=42;', 'map.set(42,3);', 'i=99;', 'touch(map);', 'touch(keys);'])
def test_map_presence_proof_rejects_mutation_and_escapes(tmp_path,mutation):
    raw=SOURCE.replace(b'{sum+=map.get',('{'+mutation+'sum+=map.get').encode())
    source,request=setup(tmp_path,raw);r=infer(source,request)
    # A blocked inference or a strict emitter diagnostic is acceptable; no generated success.
    if r['status']=='inferred':
        with pytest.raises(ParseError):prepared(tmp_path,source,r['contract'])
    else:assert r['diagnostics']


def test_factory_side_effect_is_not_silently_dropped(tmp_path):
    source,request=setup(tmp_path,SOURCE.replace(b'return e.prototype.step',b'touch();return e.prototype.step'))
    r=infer(source,request)
    assert r['status']=='blocked' and r['diagnostics']


def test_unknown_parameter_does_not_become_object_stub(tmp_path):
    source,request=setup(tmp_path);request['hosts'][0]['methodHints']={}
    r=infer(source,request);assert r['status']=='blocked';assert r['diagnostics']
