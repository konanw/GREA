import json
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.component_constructors import ComponentConstructors, ImplicitConstructors, bound_calls, implicit_base_chains
from grea.recovery.code.wasm.runtime_selection import empty_base_bodies, emitted_factory_calls, same_original_body


def test_compulsory_noop_base_chain_checks_each_registered_body():
    ctor = dict(name='.ctor', parameterCount=0, flags=6, genericContainerIndex=-1)
    methods = [dict(ctor,index=i,declaringType=i,token=str(i)) for i in range(3)]
    types = [dict(index=i,name=str(i),namespace='App',parentTypeIndex=i,methodStart=i,methodCount=1,
                  genericContainerIndex=7 if i==1 else -1) for i in range(3)]
    parents = [dict(typeKind=21,definition=dict(typeKind=18,typeDefinitionIndex=1)),dict(typeKind=18,typeDefinitionIndex=2),
               dict(typeKind=28)]
    resolver = SimpleNamespace(metadata=dict(types=types,methods=methods),
                               registered_type=lambda i:dict(parents[i],byRef=False,pinned=False))
    assemblies = {0:'App',1:'Plugin',2:'Plugin'}
    chains = implicit_base_chains(resolver,[0],{1,2},assemblies)
    assert chains == {0:(1,2)}
    records = {i:dict(kind='empty-constructor',source='',metadataMethodIndex=i,typeIndex=i,token=str(i),
                      segmentSha256='module',sha256=str(i),functionIndex=i) for i in (1,2)}
    def check():
        return empty_base_bodies(chains,resolver,assemblies,{'module'},{},lambda batch:{i:records[i] for i in batch})[0]
    assert not check()
    records[1]['sharedImplementations'] = [dict(methodSpecIndex=5)]
    assert check() == {(0,1),(1,2)}
    records[2]['source'] = 'Run();'
    assert not check()
    methods[1]['flags'] = 3
    assert not implicit_base_chains(resolver,[0],{1,2},assemblies)
    methods[1]['flags'] = 4
    methods.append(dict(ctor,index=3,declaringType=2,name='.cctor',flags=16))
    types[2]['methodCount'] += 1
    assert not implicit_base_chains(resolver,[0],{1,2},assemblies)


def test_call_requires_consumed_method_info_or_identical_shared_context():
    usage = dict(kind='generic-method',metadataMethodIndex=7,methodSpecIndex=21)
    op = dict(kind='call',metadataMethodIndex=7,source=dict(binding='generic-method-table'))
    state = dict(metadataInitializers=[dict(address=80,usage=usage)],operations=[op])
    assert bound_calls(dict(stateIR=state)) == [(7,21,80)]
    state['metadataInitializers'].append(dict(address=84,usage=dict(usage,methodSpecIndex=22)))
    assert not bound_calls(dict(stateIR=state))
    op['source'].update(methodSpecIndex=22,methodInfoAddress=84)
    assert bound_calls(dict(stateIR=state)) == [(7,22,84)]
    context = dict(contextIndex=3,metadataMethodIndex=7,methodSpecIndex=31,typeToken='t')
    op['source'] = context
    impl = dict(context=[dict(context,kind='shared-context-method')])
    assert bound_calls(dict(stateIR=state,sharedImplementations=[impl])) == [(7,31,None)]
    assert not bound_calls(dict(stateIR=state,sharedImplementations=[impl,dict(context=[])]))
    op['source'] = dict(context,moduleAddress=64,token='method')
    static = dict(context=[dict(op['source'],kind='shared-context-static-method')])
    assert bound_calls(dict(stateIR=state,sharedImplementations=[static])) == [(7,31,None)]
    static['context'][0]['token'] = 'other-method'
    assert not bound_calls(dict(stateIR=state,sharedImplementations=[static]))
    op['source'] = dict(binding='generic-method-context',methodSpecIndex=31)
    entry = dict(kind='method-context-call',methodToken='wrap',contextIndex=1,metadataMethodIndex=7,methodSpecIndex=31)
    wrapper = dict(stateIR=state,token='wrap',genericMethod=dict(context=[entry]))
    assert bound_calls(wrapper) == [(7,31,None)]
    wrapper['token'] = 'another-wrapper'
    assert not bound_calls(wrapper)
    # A static generic method called through the class context of a shared instance body.
    slot = dict(moduleAddress=64,contextIndex=7,typeToken='t',methodSpecIndex=31,token='method')
    op['source'] = dict(slot,binding='generic-instance-static-method')
    shared = dict(context=[dict(slot,kind='shared-instance-context-method',metadataMethodIndex=7)])
    assert bound_calls(dict(stateIR=state,sharedImplementations=[shared])) == [(7,31,None)]
    assert not bound_calls(dict(stateIR=state))
    assert not bound_calls(dict(stateIR=state,sharedImplementations=[shared,dict(context=[])]))
    for key, other in (('contextIndex',8),('methodSpecIndex',32),('metadataMethodIndex',9),('kind','shared-context-method')):
        changed = dict(context=[dict(shared['context'][0],**{key:other})])
        assert not bound_calls(dict(stateIR=state,sharedImplementations=[changed]))
    op['source'].pop('typeToken')
    assert not bound_calls(dict(stateIR=state,sharedImplementations=[shared]))
    state['operations'] = []
    assert not bound_calls(dict(stateIR=state))


def test_historical_gap_byte_count_is_optional_but_source_digest_and_slot_must_match():
    original = dict(segmentSha256='segment',sha256='body',functionIndex=0)
    assert same_original_body(dict(original,bytes=12),original)
    for changed in (dict(sha256='new'),dict(functionIndex=1),dict(segmentSha256='other')):
        assert not same_original_body(original,dict(original,**changed))


def test_emitted_factory_requires_the_wrapper_and_independent_caller_fragment(tmp_path):
    catalog = tmp_path/'methods.jsonl'
    rows = [dict(metadataMethodIndex=i,typeIndex=t,token=str(i),status='matched_nonempty',target='member',
                 assembly='App',sourceBody=dict(functionIndex=i,sha256=str(i),segmentSha256='module'),
                 fragmentSha256='fragment'+str(i)) for i,t in ((1,1),(2,1),(3,2),(4,3),(5,3),(6,1))]
    rows[4]['target'] = None
    catalog.write_text(''.join(json.dumps(r)+'\n' for r in rows))
    calls = {1: [(10,22,None)],2:[(1,31,48)],3:[(1,32,52)],4:[(1,33,56)],5:[(1,34,60)],6:[(1,None,None)]}
    def facts(owner,i,wrapper=False):
        if wrapper:
            return {k:rows[i-1][k] for k in ('typeIndex','token','status','sourceBody','fragmentSha256')}
        return (),(),(),calls[i]
    def discover(caller,sites,inner):
        wrapper,spec,_ = sites[0]
        assert inner(wrapper) == [(10,22,None)]
        return [dict(caller=caller,wrapper=wrapper,wrapperMethodSpec=spec,factoryMethod=10,constructor=7)]
    reader = SimpleNamespace(activate={10},discover=discover)
    def run():
        return emitted_factory_calls(lambda n:catalog, facts, reader, {1}, {1,3}, {3}, {1,4})
    proofs,pins = run()
    assert [(p['caller'],p['wrapperMethodInfoAddress']) for p in proofs] == [(2,48),(3,52)]
    assert set(pins) == {1,2,3}
    rows[1]['sourceBody'] = dict(rows[1]['sourceBody'],sha256='different')
    with pytest.raises(ValueError,match='differs'):
        run()
    calls[1] = [(11,22,None)]
    with pytest.raises(ValueError,match='lacks a bound Activator'):
        run()


def test_components_require_exact_engine_call_closed_argument_and_parameterless_constructor():
    read = ComponentConstructors.__new__(ComponentConstructors)
    read.add,read.add_type,read.activate,read.behaviour = {7},{8},set(),0
    types = [dict(index=i,flags=0,genericContainerIndex=-1,parentTypeIndex=i-1,methodStart=1,methodCount=0) for i in range(4)]
    types[2].update(methodStart=2,methodCount=1)
    types[3]['flags']=0x80
    read.md = dict(types=types,methods=[{},dict(declaringType=1,genericContainerIndex=-1),
                                       dict(index=2,name='.ctor',parameterCount=0,flags=1)])
    types[1]['genericContainerIndex']=5
    closed = dict(typeKind=18,typeDefinitionIndex=2)
    var = dict(typeKind=19,genericContainerIndex=5,number=0,byRef=False,pinned=False)
    read.resolver=SimpleNamespace(registered_type=lambda i:dict(typeDefinitionIndex=i),
                                  usage=lambda address:dict(kind='il2cpp-type',type=closed))
    read.specification=lambda site:{10:([closed],[]),11:([],[var]),12:([],[closed])}[site[1]]
    helper=lambda method:[(9,11,None),(7,11,None)] if method==1 else []
    proofs=read.discover(6,[(1,10,80),(7,12,100),(8,None,60),(9,None,60)],helper)
    assert [(p.get('wrapper'),p['constructor']) for p in proofs]==[(1,2),(None,2),(None,2)]
    assert proofs[0]['wrapperMethodSpec']==10 and proofs[0]['addComponentMethodSpec']==11
    assert proofs[2]['typeArgumentAddress']==60
    var['genericContainerIndex']=4
    assert not read.discover(6,[(1,10,80)],helper)
    assert read.constructor(dict(typeKind=18,typeDefinitionIndex=3)) is None
    types[2]['parentTypeIndex']=-1
    assert read.constructor(closed) is None


def test_core_activator_closes_a_wrapper_and_requires_a_public_instance_constructor():
    def owner(i,name,first,count,container=-1):
        return dict(index=i,name=name,namespace='System',declaringIl2CppTypeIndex=-1,methodStart=first,
                    methodCount=count,genericContainerIndex=container,flags=0,parentTypeIndex=-1)
    types = [owner(0,'Activator',0,2),owner(1,'Wrapper',2,1,7),owner(2,'Item',3,1),owner(3,'Activator',4,1)]
    factory = dict(index=0,name='CreateInstance',declaringType=0,flags=0x16,parameterCount=0,
                   genericContainerIndex=8,returnTypeIndex=3)
    ctor = dict(index=3,name='.ctor',declaringType=2,flags=6,parameterCount=0,genericContainerIndex=-1)
    methods = [factory,dict(factory,index=1,parameterCount=1),dict(index=2,declaringType=1,genericContainerIndex=-1),
               ctor,dict(factory,index=4,declaringType=3)]
    ret = dict(methodParameter=True,genericContainerIndex=8,number=0,byRef=False,pinned=False)
    resolver = SimpleNamespace(metadata=dict(types=types,methods=methods),raw_metadata=b'',registered_type=lambda i:ret)
    reader = ImplicitConstructors(resolver,{0:'mscorlib',3:'AnotherAssembly'},components=False,factories=True)
    assert reader.activate == {0}
    arg = dict(typeKind=18,typeDefinitionIndex=2)
    var = dict(typeKind=19,genericContainerIndex=7,number=0,byRef=False,pinned=False)
    specs = {9:([arg],[]),10:([],[var]),11:([],[arg])}
    reader.specification = lambda site: specs[site[1]]
    helper = lambda i: [(0,10,None)] if i==2 else []
    calls = [(2,9,60),(0,11,64),(4,11,68)]
    results = reader.discover(5,calls,helper)
    assert [(p.get('wrapper'),p['factoryMethodSpec'],p['constructor']) for p in results] == [(2,10,3),(None,11,3)]
    var['genericContainerIndex'] = 9
    assert len(reader.discover(5,calls,helper)) == 1
    ctor['flags'] = 1
    assert not reader.discover(5,calls,helper)


def test_factory_dispatch_closes_the_parameter_used_as_the_interface_receiver():
    reader=ImplicitConstructors.__new__(ImplicitConstructors)
    reader.md=dict(methods=[dict(declaringType=9)])
    var=dict(typeKind=30,genericContainerIndex=7,number=0,byRef=False,pinned=False)
    reader.specification=lambda call:([],[var])
    site=(0,'interface',1,'t')
    class Virtual:
        def implementations(self, actual, *, receiver):
            assert actual==site and receiver==3
            yield dict(implementation=20,receiverTypeIndex=receiver,declaration=0)
    def dispatch(origin,owner=9,method=5,spec=4):
        proof=dict(caller=1,wrapper=2,wrapperMethodSpec=44,factoryMethod=5,factoryMethodSpec=4,typeIndex=3)
        return list(reader.dispatch_targets(proof,[(method,spec,origin,owner,8,15,site,None)],Virtual(),{9:True,10:True}))
    edge,=dispatch('method-var:7:0')
    assert (edge['producerInstruction'],edge['dispatchInstruction'],edge['wrapperMethodSpec'],edge['implementation'])==(8,15,44,20)
    assert not dispatch('class-var:7:0') and not dispatch('method-var:7:1') and not dispatch('method-var:8:0')
    assert not dispatch('method-var:7:0',owner=10) and not dispatch('method-var:7:0',spec=5)
    var['pinned']=True
    assert not dispatch('method-var:7:0')
