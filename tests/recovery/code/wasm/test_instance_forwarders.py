import hashlib
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.wasm_instance_forwarders import recover
from grea.recovery.code.wasm.wasm_shared_instances import InstanceContext


def forward(*, getter=True, final=True, widen=True, output=2, result_kind=2, extra=b''):
    def value(kind,name,**fields):
        return dict(typeKind=kind,name=name,byRef=False,pinned=False,**fields)
    def variable(container,number,name):
        return value(19,name,genericContainerIndex=container,genericParameterIndex=2*container+number,number=number)
    k,t=variable(0,0,'K'),variable(0,1,'T')
    dk,dt=variable(1,0,'TKey'),variable(1,1,'TValue')
    boolean=value(2,'bool')
    record=value(28,'object')
    ref=value(18,'Map',typeDefinitionIndex=1)
    map_=value(21,'Map<K,T>',definition=ref,arguments=[k,t])
    def method(i,owner,name,flags,returns):
        return dict(index=i,declaringType=owner,name=name,flags=flags,genericContainerIndex=-1,returnTypeIndex=returns,token=hex(i+1))
    methods=[method(0,0,'Read',6,0),method(1,0,'get_Entries',0x806,1),method(2,1,'Lookup',0x46|(0x20 if final else 0),2)]
    owner=dict(index=0,genericContainerIndex=0,flags=1)
    target=dict(index=1,genericContainerIndex=1,flags=1)
    arguments=[[k,dict(t,byRef=True,address=20),boolean],[],[dk,dict(dt,byRef=True,address=24)]]
    resolver=SimpleNamespace(metadata=dict(methods=methods,types=[owner,target]),image=SimpleNamespace(word=lambda address:2),
              registered_type=lambda i:[boolean,map_,value(result_kind,'bool' if result_kind==2 else 'int')][i],name=lambda i:['Entry','Map'][i])
    specs={0:(0,[value(8,'int'),record],[]),1:(0,[value(11,'ulong'),record],[]),2:(1,[k,t],[]),3:(2,[k,t],[])}
    def substitute(td,args):
        if 'definition' in td:
            return dict(td,arguments=[substitute(a,args) for a in td['arguments']])
        return args[0][td['number']] if td['typeKind']==19 else td
    def entry(which,abi):
        e=bytes((0x20,4,0x28,2,16,0x28,2,96,0x28,2,4*which))
        return e+e+bytes((0x28,2,4,0x11,abi,0))
    modules={};functions={};data={};types={};bindings={};registrations=[]
    for n,width in enumerate((127,126)):
        sh=str(n)
        body=b'\x00\x20\x00'+entry(0,0)+bytes((0x20,1,0x20,output))+entry(1,1)+extra+b'\x0f\x0b'
        cb=dict(functionIndex=n,offset=0,bytes=len(body),sha256=hashlib.sha256(body).hexdigest(),
                typeSignature=dict(params=[127,width,127,127,127],results=[127]))
        modules[sh]={n:cb};functions[n]=(cb,body,sh);data[sh]=body
        types[sh]={0:dict(params=[127,127],results=[127]),1:dict(params=[127,width if widen else 127,127,127],results=[127])}
        bindings[sh]=dict(globals=[])
        registrations.append((n,0,sh,n))
    return recover(methods[0],owner,'public bool Read(K key, out T row, bool quiet) { }',['key','row','quiet'],
        resolver=resolver,param_types=lambda m:arguments[m['index']],variables=[k,t],registrations=registrations,
        slots={0:0,1:1},functions=functions,modules=modules,data=data,types=types,imports={},bindings=bindings,
        specifications=[(0,0),(1,0)],method_spec=specs.__getitem__,sharing=lambda a,b:{} if a==b else None,
        variants=lambda args:[args],context=lambda ti,n,kind:(n+2,dict(contextIndex=n)),accessible=lambda *args:True,
        property_of=lambda *args:dict(propertyName='Entries',propertyToken='0x17000001',propertyKind='get',propertyIndexParameters=0) if getter else None,
        substitute=substitute,reference=lambda td:td['typeKind'] in (18,21,28),make_context=InstanceContext)


def test_forwarded_reference_preserves_property_signature_and_64_bit_key():
    body=forward()
    assert body['source']=='return this.@Entries.@Lookup(@key, out @row);'
    assert body['dependenciesNotClaimedRestored']==[1,2]
    assert [r['abi']['params'][1] for r in body['sharedImplementations']]==[127,126]
    assert body['sharedInstance']['forwardedParameters']==[0,1]


@pytest.mark.parametrize('change',[dict(getter=False),dict(final=False),dict(widen=False),dict(output=3),
                                   dict(result_kind=8),dict(extra=b'\x41\x01\x1a')])
def test_wrong_target_abi_reference_or_additional_effect_is_not_forwarded(change):
    with pytest.raises(ValueError):
        forward(**change)
