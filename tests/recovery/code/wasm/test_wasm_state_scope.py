"""Def/use scope, entry values and native execution of synthetic lifted methods."""
import json
import re
import struct
import subprocess
from pathlib import Path

import pytest

from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
from grea.recovery.code.wasm.wasm_state_ir import _lower, local_webs, lower


INT=dict(identity='int',storage='int',type='int')
N=dict(INT,name='n')
NEXT=dict(metadataMethodIndex=7,owner='Probe',name='Next',static=True,
          parameters=[INT],result=INT,evidence={})


def general(body, result=INT, parameters=None, **options):
    return _lower(bytes.fromhex(body)if isinstance(body,str)else body,{},
                  [N]if parameters is None else parameters,result,
                  object_abi=True,general=True,owner_type='Probe',**options)


def test_join_keeps_entry_definition_from_predecessor_without_assignment():
    # block { if (n) break; local3 = 7; } return local3
    body=bytes.fromhex('01017f024020010d00410721030b20030b')
    nodes=tree(instructions(body,state_constants=True,typed_locals=True,object_abi=True)[0])
    uses,_,webs=local_webs(nodes)
    web=webs[uses[id(nodes[-1])]]
    assert web['local']==3 and 'entry'in web['defs'] and len(web['defs'])==2
    source=general(body)['source']
    assert re.search(r'int greaVar3_\d+ = default;',source)
    assert 'greaAlias'not in source


def test_single_definition_only_moves_declaration_when_used_outside_block():
    # loop { alias = Next(i); if (i >= n) break; i++; } return alias
    body='01027f41002103024003402003410010072104200320014e0d01200341016a21030c000b0b20040b'
    result=lower(bytes.fromhex(body),{},[N],INT,object_abi=True,
                 owner_type='Probe',calls={('direct',7,0):NEXT})
    source=result['source']
    decl=re.search(r'int (greaAlias\d+);',source)
    assert decl and source.index(decl[0])<source.index('_start: ;')
    assert source.index('_start: ;')<source.index('Probe.@Next(')<source.index(decl[1]+' =')
    assert len(re.findall(r'Probe\.@Next\(',source))==1
    assert result['dependenciesNotClaimedRestored']==[7]
    # A same-scope alias keeps its inferred declaration and expression position.
    assert 'int greaAlias'not in general('01017f4107210320030b')['source']


def test_symbolic_pointer_alias_keeps_source_identity_across_block():
    scalar=dict(identity='float',storage='float',type='float',target='value')
    source=general('01017f0240412028020028025c21030b20032a02000b',
                   dict(identity='float',storage='float',type='float'),
                   static_fields={12:dict(type='Owner',fields={0:scalar})},
                   resolve_usage=lambda _:dict(kind='type-info',type=dict(typeDefinitionIndex=12)))['source']
    assert 'Owner.@value'in source and '= Owner;'not in source


def test_only_proven_unused_hidden_local_reads_are_omitted_from_webs():
    obj=dict(identity='object',storage='reference',type='object')
    ps=[N,dict(INT,name='value'),dict(obj,name='item')]
    # The i32 slot 2 changes from int to object on just one path. Its merged
    # value is used only as Done's proven dead MethodInfo, not a C# argument.
    body='0020010440200321020b200210080b'
    done=dict(metadataMethodIndex=8,owner='Probe',name='Done',static=True,
              parameters=[],result=dict(identity='void',storage='void',type='void'),
              methodInfoUnused=True,evidence={})
    result=general(body,done['result'],ps,calls={('direct',8,0):done})
    assert 'Probe.@Done();'in result['source']
    omitted=[r for r in result['stateIR']['operations']if r['kind']=='unused-hidden-local-read']
    assert len(omitted)==1 and omitted[0]['local']==2 and omitted[0]['metadataMethodIndex']==8
    indirect=body.replace('20021008','20024109110000')
    assert 'Probe.@Done();'in general(indirect,done['result'],ps,calls={('indirect',9,0):done})['source']
    with pytest.raises(ValueError,match='control-flow local type differs'):
        general(indirect,done['result'],ps,calls={('indirect',9,0):dict(done,methodInfoUnused=False)})
    for unproved in (dict(done,methodInfoUnused=False),dict(done,genericSpecification={'methodSpecIndex':1})):
        with pytest.raises(ValueError,match='control-flow local type differs'):
            general(body,done['result'],ps,calls={('direct',8,0):unproved})
    # An invalid source local is never excused by an unused call parameter.
    with pytest.raises(ValueError,match='unbound local'):
        general('00207f10080b',done['result'],ps,calls={('direct',8,0):done})


def joined_receiver(common=True):
    from recovery.code.wasm.test_wasm_state_methods import field
    child=dict(field('reference','18:2','Child','JoinChild'),typeDefinitionIndex=2)
    fields={8:child,12:field('int','int','Count','int')}
    base=dict(identity='18:0',storage='reference',type='JoinBase',typeDefinitionIndex=0)
    record=dict(metadataMethodIndex=9,owner='JoinBase',name='Record',static=False,
                receiverIdentity='18:0',receiverTypeIndex=0,parameters=[INT],
                result=dict(identity='void',storage='void',type='void'),evidence={})
    # Read an owner-only field before the reassignment, then a child-only field
    # on the assignment path, and finally the shared base receiver on both paths.
    body='0002400340'+'200028020c410010071a'+'20010440'+'20002802082100'+\
         '2000280210410010071a'+'0b'+'2000410541001009'+'0c010b0b0b'
    return lower(bytes.fromhex(body),fields,[N],record['result'],object_abi=True,
        owner_type='Probe',owner_index=1,calls={('direct',7,0):NEXT,('direct',9,0):record},
        reference_layout=lambda ti:{16:field('int','int','Value','int')}if ti==2 else fields if ti==1 else{},
        receiver_compatible=lambda a,b:a==b or b==0 and a in (1,2),
        common_reference=(lambda a,b:dict(base)if {a.get('typeDefinitionIndex'),b.get('typeDefinitionIndex')}<={0,1,2}else None)if common else None)


def test_reference_merge_keeps_each_read_type_and_requires_common_base_proof():
    result=joined_receiver();source=result['source']
    assert re.search(r'JoinBase greaVar0_\d+ = this;',source)
    assert 'this.@Count'in source and '((JoinChild)greaVar0_'in source
    assert '.@Record('in source
    assert any(r['kind']=='single-reaching-definition'for r in result['stateIR']['operations'])
    with pytest.raises(ValueError,match='control-flow local type differs'):joined_receiver(False)


def pending_factory(optional=True,generic=False,construct=True,*,body_override=None,missing_constructor=False,**options):
    from recovery.code.wasm.test_wasm_state_ir import HELPER, VOID
    name='GenericPayload<int>'if generic else'Payload'
    result=dict(identity='generic:'+name if generic else'18:12',storage='reference',type=name)
    klass=dict(name='GenericPayload`1<int>',definition=dict(name='GenericPayload`1',typeDefinitionIndex=12),arguments=[dict(name='int')])if generic else dict(name=name,typeDefinitionIndex=12)
    usage=dict(kind='generic-method',metadataMethodIndex=6,methodSpecIndex=1,classArguments=[dict(name='int')],methodArguments=[])
    ctor=dict(metadataMethodIndex=6,name='.ctor',owner=name,static=False,constructor=True,
              receiverTypeIndex=12,receiverTypeName=name,receiverIdentity='18:12',parameters=[INT],result=VOID,evidence={})
    if generic:ctor['genericSpecification']=dict(methodSpecIndex=1,classArguments=['int'],methodArguments=[])
    # Zero bypass, or alloc -> local.tee -> argument effect -> constructor ->
    # block exit -> merged return. The object cannot escape before construction.
    body='01017f02400340'+('2001450d01'if optional else'')+'41e4002802001005'+\
        ('2203200141001007'+('41c801280200'if generic else'4100')+'1006'if construct else'2103')+'0c010b0b20030b'
    if body_override is not None:body=body_override
    return lower(bytes.fromhex(body),{},[N],result,object_abi=True,owner_type='Probe',owner_index=1,
        resolve_usage=lambda a:dict(kind='type-info',type=klass)if a==100 else usage,
        static_fields=lambda ti:dict(type=name,fields={})if ti==12 and not generic else None,
        calls={('direct',7,0):NEXT,**({}if missing_constructor else{('direct',6,0):ctor})},
        generic_calls=lambda key,u:ctor if key==('direct',6,0)and not missing_constructor else None,
        allocators={('direct',5,0):dict(sourceHelper=HELPER)},
        allocation_facts=lambda ti:dict(valueType=False,abstract=False,generic=generic),
        function_signature=lambda fn:dict(params=[0x7f]*(3 if fn==6 else 2 if fn==7 else 1),results=[0x7f]if fn==7 else[]),**options)


@pytest.mark.parametrize('generic',[False,True])
def test_pending_local_publishes_the_constructed_value_after_the_exact_constructor(generic):
    for optional in (False,True):
        result=pending_factory(optional,generic);source=result['source']
        assert source.index('Probe.@Next(')<source.index('new '+('GenericPayload<int>'if generic else'Payload')+'(')
        assert 'greaNew'not in source
        assert result['dependenciesNotClaimedRestored']==[6,7]
    with pytest.raises(ValueError,match='pending allocation crosses|never reaches'):
        pending_factory(generic=generic,construct=False)


def test_constructed_reference_joins_only_its_own_pending_allocation_and_explicit_null():
    # local 3 starts at an explicit zero. One branch fills it with a newly constructed object.
    # The saved allocation is read before its constructor, then published on this branch.
    prefix='01017f4100210302402001450d00'
    allocation='41e40028020010052203'
    constructor='20014100100741001006'
    suffix='0b20030f0b'
    lifted=pending_factory(body_override=prefix+allocation+constructor+suffix)
    assert 'Payload greaVar3_' in lifted['source'] and '= null;' in lifted['source']
    assert lifted['source'].index('Probe.@Next(')<lifted['source'].index('new Payload(')
    assert lifted['dependenciesNotClaimedRestored']==[6,7]
    with pytest.raises(ValueError):
        pending_factory(body_override=prefix.replace('41002103','41012103')+allocation+constructor+suffix)
    with pytest.raises(ValueError):
        pending_factory(body_override=prefix+allocation+'1a'+suffix)


def test_failed_constructor_has_one_root_and_preserves_independent_failures():
    diagnosed=pending_factory(missing_constructor=True,diagnostic=True)
    assert len(diagnosed['blockers'])==1 and 'call target'in diagnosed['blockers'][0]['reason']
    partial=pending_factory(missing_constructor=True,diagnostic=True,partial=True)
    assert partial['partial'] and len(partial['blockers'])==1
    assert any(not g['root']and 'pending allocation'in g['reason']for g in partial['gaps'])
    assert 'GreaGap.Unrecovered('in partial['source'] and 'greaNew'not in partial['source']
    # A separate unsupported call after the failed allocation remains a root.
    body='01017f024003402001450d0141e40028020010052203200141001007410010060c010b0b20031a4100100841000b'
    other=pending_factory(body_override=body,missing_constructor=True,diagnostic=True)
    assert len(other['blockers'])==2


BRANCH_CONSTRUCTION = ('01017f41e40028020010052103024020010440'
                       '20034101410010060c010b20034102410010060b20030b')


def test_mutually_exclusive_constructors_publish_a_common_local():
    result = pending_factory(body_override=BRANCH_CONSTRUCTION)
    text = result['source']
    assert result['dependenciesNotClaimedRestored'] == [6]
    assert text.count('new Payload(') == 2 and '((int)(1))' in text and '((int)(2))' in text
    assigned = re.findall(r'(\w+) = greaObject\d+;', text)
    assert len(assigned) == 2 and assigned[0] == assigned[1] and 'else' in text
    # Reading the pending receiver to decide whether to construct is a different operation.
    with pytest.raises(ValueError):
        pending_factory(body_override=BRANCH_CONSTRUCTION.replace('024020010440','024020030440'))


def test_constructor_on_an_alternate_path_keeps_a_gap_without_leaking_a_branch_value():
    # Allocation before an if; either construct and return, or construct after
    # the if. Publishing the first constructor globally would bind the second
    # path to an out-of-scope C# temporary and to the wrong runtime object.
    body='01017f0240034041e4002802001005210320010440200341014100100620030f0b20034102410010060c010b0b20030b'
    with pytest.raises(ValueError,match='pending construction crosses'):
        pending_factory(body_override=body)
    partial=pending_factory(body_override=body,diagnostic=True,partial=True)
    assert partial['partial'] and any('pending construction crosses'in g['reason']for g in partial['gaps'])
    assert 'new Payload(1)'not in partial['source'] and 'greaNew'not in partial['source']


def test_generic_event_accessor_does_not_emit_an_illegal_method_call():
    done=dict(metadataMethodIndex=8,owner='Probe',name='add_Changed',static=True,
              parameters=[],result=dict(identity='void',storage='void',type='void'),evidence={},
              genericSpecification=dict(methodSpecIndex=1))
    with pytest.raises(ValueError,match='event accessor requires source event identity'):
        general('00410010080b',done['result'],calls={('direct',8,0):done})


def test_native_scope_and_entry_values_preserve_control_flow_and_call_order(tmp_path):
    sdk=Path('/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/Resources/Scripting/DotNetSdk')
    compilers=sorted((sdk/'sdk').glob('*/Roslyn/bincore/csc.dll'))
    ref_dirs=sorted((sdk/'packs/Microsoft.NETCore.App.Ref').glob('*/ref/net*'))
    runtimes=sorted((sdk/'shared/Microsoft.NETCore.App').glob('*'))
    if not(sdk/'dotnet').is_file()or not compilers or not ref_dirs or not runtimes:
        pytest.skip('Installed Unity .NET SDK and runtime unavailable')
    methods=[]
    def add(name,body,result=INT,parameters=None,signature='int n',**options):
        lifted=general(body,result,parameters,**options)
        methods.append('public '+result['type']+' '+name+'('+signature+') {\n'+lifted['source']+'\n}')
    loop='01027f41002103024003402003410010072104200320014e0d01200341016a21030c000b0b20040b'
    add('Loop',loop,calls={('direct',7,0):NEXT})
    add('Branch','01017f2001044041054100100721030b20030b',calls={('direct',7,0):NEXT})
    add('EarlyReturn','01017f20010440410721030541090f0b20030b')
    add('JumpTable','01017f0240410541001007210320010e0100000b20030b',calls={('direct',7,0):NEXT})
    add('Parameter','0020010440410721020b20020b',parameters=[N,dict(INT,name='value')],signature='int n, int value')
    for name,abi,constant,kind in [('Float',0x7d,b'\x43'+struct.pack('<f',1.5),'float'),
                                  ('Double',0x7c,b'\x44'+struct.pack('<d',2.5),'double'),
                                  ('Wide',0x7e,bytes.fromhex('4207'),'ulong')]:
        body=bytes([1,1,abi])+bytes.fromhex('024020010d00')+constant+bytes.fromhex('21030b20030b')
        add(name,body,dict(identity=kind,storage=kind,type=kind))
    obj=dict(identity='object',storage='reference',type='object')
    add('Reference','01017f20010440200221040b20040b',obj,[N,dict(obj,name='value')],signature='int n, object value')
    void=dict(identity='void',storage='void',type='void')
    done=dict(metadataMethodIndex=8,owner='Probe',name='Done',static=True,parameters=[],
              result=void,methodInfoUnused=True,evidence={})
    add('DeadHidden','0020010440200321020b200210080b',void,
        [N,dict(INT,name='value'),dict(obj,name='item')],signature='int n, int value, object item',calls={('direct',8,0):done})
    add('DeadHiddenIndirect','0020010440200321020b200241091100000b',void,
        [N,dict(INT,name='value'),dict(obj,name='item')],signature='int n, int value, object item',calls={('indirect',9,0):done})
    # A call result used only for the ignored argument must still be evaluated.
    add('HiddenEffect','0041054100100710080b',void,calls={('direct',7,0):NEXT,('direct',8,0):done})
    methods.append('public void Joined(int n) {\n'+joined_receiver()['source']+'\n}')
    for generic in (False,True):
        typename='GenericPayload<int>'if generic else'Payload'
        for optional in (False,True):
            methods.append('public '+typename+' Factory'+str(int(generic))+str(int(optional))+'(int n) {\n'+pending_factory(optional,generic)['source']+'\n}')
    choice = pending_factory(body_override=BRANCH_CONSTRUCTION)
    methods.append('public Payload ChooseFactory(int n) {\n'+choice['source']+'\n}')
    failed=pending_factory(missing_constructor=True,diagnostic=True,partial=True)
    methods.append('public Payload FailedFactory(int n) {\n'+failed['source']+'\n}')
    alternate='01017f0240034041e4002802001005210320010440200341014100100620030f0b20034102410010060c010b0b20030b'
    guarded=pending_factory(body_override=alternate,diagnostic=True,partial=True)
    methods.append('public Payload AlternateFactory(int n) {\n'+guarded['source']+'\n}')
    source='''using System; using System.Collections.Generic;
public class Payload { public int Value; public Payload(int value) { Probe.RecordMarker(1000 + value); if(value < 0) throw new ArgumentException(); Value=value; } }
public class GenericPayload<T> { public int Value; public GenericPayload(int value) { Probe.RecordMarker(2000 + value); if(value < 0) throw new ArgumentException(); Value=value; } }
public class JoinBase { public int Marker = 1; public void Record(int value) { Probe.RecordMarker(Marker * 100 + value); } }
public class JoinChild : JoinBase { public int Value; }
public class Probe : JoinBase {
    public JoinChild Child = new JoinChild { Marker = 2, Value = 23 };
    public int Count = 10;
    static List<int> trace = new List<int>();
    public static void RecordMarker(int value) { trace.Add(value); }
    public static int Next(int value) { trace.Add(value); return value * 10 + 1; }
    public static void Done() { trace.Add(99); }
    static void Check(bool ok) { if (!ok) throw new Exception("Lifted behavior differs"); }
'''+ '\n'.join(methods)+'''
    public static int Main() {
        var probe = new Probe();
        foreach (int n in new [] { 0, 1, 5 }) {
            trace.Clear(); Check(probe.Loop(n) == n * 10 + 1);
            Check(trace.Count == n + 1);
            for (int i = 0; i <= n; i++) Check(trace[i] == i);
        }
        trace.Clear(); Check(probe.Branch(0) == 0 && trace.Count == 0);
        Check(probe.Branch(1) == 51 && trace.Count == 1 && trace[0] == 5);
        Check(probe.EarlyReturn(0) == 9 && probe.EarlyReturn(1) == 7);
        foreach (int n in new [] { -1, 0, 1, 99 }) {
            trace.Clear(); Check(probe.JumpTable(n) == 51 && trace.Count == 1);
        }
        Check(probe.Parameter(0, 31) == 31 && probe.Parameter(1, 31) == 7);
        Check(probe.Float(1) == 0f && probe.Float(0) == 1.5f);
        Check(probe.Double(1) == 0d && probe.Double(0) == 2.5d);
        Check(probe.Wide(1) == 0UL && probe.Wide(0) == 7UL);
        var item = new object();
        Check(probe.Reference(0, item) == null && ReferenceEquals(probe.Reference(1, item), item));
        trace.Clear(); probe.DeadHidden(0, 17, item); probe.DeadHidden(1, 17, item);
        Check(trace.Count == 2 && trace[0] == 99 && trace[1] == 99);
        trace.Clear(); probe.DeadHiddenIndirect(0, 17, item); probe.DeadHiddenIndirect(1, 17, item);
        Check(trace.Count == 2 && trace[0] == 99 && trace[1] == 99);
        trace.Clear(); probe.HiddenEffect(0);
        Check(trace.Count == 2 && trace[0] == 5 && trace[1] == 99);
        trace.Clear(); probe.Joined(0);
        Check(trace.Count == 2 && trace[0] == 10 && trace[1] == 105);
        trace.Clear(); probe.Joined(1);
        Check(trace.Count == 3 && trace[0] == 10 && trace[1] == 23 && trace[2] == 205);
        trace.Clear(); Check(probe.Factory01(0) == null && probe.Factory11(0) == null && trace.Count == 0);
        Check(probe.Factory01(1).Value == 11 && trace.Count == 2 && trace[0] == 1 && trace[1] == 1011);
        trace.Clear(); Check(probe.Factory11(2).Value == 21 && trace.Count == 2 && trace[0] == 2 && trace[1] == 2021);
        trace.Clear(); Check(probe.Factory00(0).Value == 1 && probe.Factory10(0).Value == 1);
        Check(trace.Count == 4 && trace[0] == 0 && trace[1] == 1001 && trace[2] == 0 && trace[3] == 2001);
        trace.Clear(); try { probe.Factory01(-1); return 1; } catch (ArgumentException) {}
        Check(trace.Count == 2 && trace[0] == -1 && trace[1] == 991);
        trace.Clear(); try { probe.FailedFactory(1); return 1; } catch (Grea.Recovery.GreaGapException) {}
        Check(trace.Count == 1 && trace[0] == 1);
        trace.Clear(); Check(probe.ChooseFactory(1).Value == 1 && probe.ChooseFactory(0).Value == 2);
        Check(trace.Count == 2 && trace[0] == 1001 && trace[1] == 1002);
        trace.Clear(); try { probe.AlternateFactory(1); return 1; } catch (Grea.Recovery.GreaGapException) {}
        Check(trace.Count == 0);
        Check(probe.AlternateFactory(0).Value == 2 && trace.Count == 1 && trace[0] == 1002);
        return 0;
    }
}'''
    code=tmp_path/'Probe.cs';code.write_text(source)
    assembly=tmp_path/'Probe.dll';rsp=tmp_path/'compile.rsp'
    gap_source=Path(__file__).resolve().parents[4]/'src/grea/recovery/targets/unity_source/GreaGap.cs'
    rsp.write_text('\n'.join(['-nologo','-target:exe',f'-out:"{assembly}"',
        *[f'-r:"{p}"'for p in sorted(ref_dirs[-1].glob('*.dll'))],f'"{code}"',f'"{gap_source}"']))
    compiled=subprocess.run([str(sdk/'dotnet'),str(compilers[-1]),'@'+str(rsp)],capture_output=True,text=True,timeout=60)
    assert compiled.returncode==0,compiled.stdout+compiled.stderr
    (tmp_path/'Probe.runtimeconfig.json').write_text(json.dumps(dict(runtimeOptions=dict(
        tfm=ref_dirs[-1].name,framework=dict(name='Microsoft.NETCore.App',version=runtimes[-1].name)))))
    ran=subprocess.run([str(sdk/'dotnet'),str(assembly)],cwd=tmp_path,capture_output=True,text=True,timeout=30)
    assert ran.returncode==0,ran.stdout+ran.stderr
def test_terminal_address_choice_preserves_the_instance_offset_and_static_load_on_its_own_branch():
    from grea.recovery.code.wasm.wasm_state_branches import conditional_field_load
    read,write=(0x20,4),(0x21,1)
    load=(0x28,2,4)
    yes=[read,(0x41,24),(0x6a,),write,(0x0c,1)]
    static=[(0x41,412),(0x28,2,0),(0x28,2,92)]
    def make(arm,tail,ending):
        return [(0x02,[read,(0x04,arm,[])]+tail+[write],[]),(0x20,1),load,ending]
    nodes=make(yes,static,(0x0f,))
    facts=[dict(address=412,usage=dict(kind='type-info'))]
    result,proof=conditional_field_load(nodes,facts)
    expected=[read,(0x28,2,28),write,(0x0c,1)]
    assert result==[(0x02,[read,(0x04,expected,[])]+static+[load,write],[]),(0x20,1),(0x0f,)]
    assert proof['instanceOffset']==24 and proof['memberOffset']==4 and proof['staticTypeAddress']==412
    assert conditional_field_load(nodes,[])[1] is None
    for other in (make(yes+[(0x10,20)],static,(0x0f,)),make(yes[:-1]+[(0x0c,2)],static,(0x0f,)),
                  make(yes,static+[(0x10,20)],(0x0f,)),make(yes,static,(0x1a,))):
        assert conditional_field_load(other,facts)[1] is None
