import hashlib,json
import pytest
from grea.recovery.code.wasm.method_dependencies import from_reports


def test_called_and_static_owners_expand_declarations_without_method_adoption(tmp_path):
    source=dict(metadata={'sha256':'m'},dump={'sha256':'d'},segments=[{'sha256':'s'}]);md=dict(methods=[dict(declaringType=0),dict(declaringType=1)],types=[{}, {}, {}]);r=dict(source=source,matchedMethods=[dict(metadataMethodIndex=0,typeIndex=0,dependenciesNotClaimedRestored=[1],stateIR=dict(metadataInitializers=[dict(usage=dict(kind='type-info',type=dict(typeDefinitionIndex=2)))]))]);p=tmp_path/'r.json';p.write_text(json.dumps(r));spec=dict(source,methodDependencyReports=[dict(path='r.json',sha256=hashlib.sha256(p.read_bytes()).hexdigest())]);assert from_reports(tmp_path,spec,md)=={0:[dict(typeIndex=1,member='generated-body 0'),dict(typeIndex=2,member='generated-body 0')]}
    with pytest.raises(ValueError,match='another source'):from_reports(tmp_path,dict(spec,metadata={'sha256':'wrong'}),md)
    r['matchedMethods'][0]['dependenciesNotClaimedRestored']=[99];p.write_text(json.dumps(r));spec['methodDependencyReports'][0]['sha256']=hashlib.sha256(p.read_bytes()).hexdigest()
    with pytest.raises(ValueError,match='Callee'):from_reports(tmp_path,spec,md)
