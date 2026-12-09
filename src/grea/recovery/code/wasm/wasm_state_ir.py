"""Composable typed state expressions and structured branches, without a VM.

The IR retains source fields and instruction ordinals. Unknown calls, pointer
arithmetic, loops, unsupported struct ABI and exception handlers remain explicit gaps.
"""
import re
from dataclasses import dataclass, replace
from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
from grea.recovery.code.wasm.wasm_state_methods import MEMORY, field_at
from grea.recovery.code.wasm.wasm_value_abi import record_initializer


@dataclass(frozen=True)
class Value:
    text: str
    identity: str
    storage: str
    members: object = None
    root: int | None = None
    constant: int | None = None
    writable_receiver: bool = False
    type: str | None = None
    delegate: object = None
    reference_key: int | None = None
    dispatch: object = None
    source_type_index: int | None = None
    allocation: object = None
    method_usage: object = None
    interior: int | None = None
    scaled: tuple | None = None
    element: object = None
    generic_definition: int | None = None
    generic_arguments: object = None
    rgctx: tuple | None = None
    parameter_location: object = None


# IL2CPP SZArray on wasm32: klass, monitor, bounds, max_length, then data at 16.
ARRAY_LENGTH={12:dict(identity='int',storage='int',type='int',target='Length',readOnly=True)}
# IL2CPP String: klass, monitor, length at 8, UTF-16 chars from 12; immutable.
STRING_LENGTH={8:dict(identity='int',storage='int',type='int',target='Length',readOnly=True)}
STRING_CHAR=dict(identity='char',storage='char',type='char',readOnly=True)
NUMERIC_EXTRA=frozenset((0x67,0x68,0x69,0x6d,0x6e,0x6f,0x70,0x77,0x78,0x79,0x7a,0x7b,0x7f,0x80,0x81,0x82,0x89,0x8a,0x8d,0x8e,0x8f,0x90,0x96,0x97,0x98)
    +tuple(range(0x61,0x67))+tuple(range(0x99,0xa7))+(0xa8,0xa9,0xaa,0xab,0xae,0xaf,0xb0,0xb1)+tuple(range(0xb4,0xc5)))
ELEMENT_SIZES={'bool':1,'byte':1,'sbyte':1,'char':2,'short':2,'ushort':2,'int':4,'uint':4,'enum':4,'float':4,'reference':4,'long':8,'ulong':8,'double':8}


def csharp_type(name):
    """Render a resolver type name as C# source; None when not representable."""
    import re
    text=re.sub(r',\s*',', ',re.sub(r'`\d+','',name))
    return text if re.fullmatch(r'[A-Za-z_][\w.]*(?:<[\w.<>, \[\]]+>)?(?:\[\])*',text) else None


CONTROL_FLOW_GAPS=('Object IR block exit shape is unproved','Object IR block has additional jump targets','Conditional block exit prefix has another jump',
    'State dispatch exits/fallthrough are unproved','State dispatch case has another jump target','State IR unsupported instruction 0x3',
    'State IR unsupported instruction 0xc','State IR unsupported instruction 0xd','State IR unsupported instruction 0xe',
    'State IR unreachable tail requires separate control-flow proof','Object IR branch local identity merge is unproved')


def local_webs(nodes, ignored_reads=frozenset()):
    """Reaching definitions over structured WASM, split into def/use webs.

    Returns (use_web, def_web, webs): webs[w] contains local, defs and an optional
    crossesScope flag for a single definition used outside its C# block. A def is
    'entry' (parameter value or wasm zero) or the id() of a local.set/tee row.
    Coalesced locals with disjoint live ranges become separate webs.
    """
    uses={}
    def join(states):
        states=[x for x in states if x is not None]
        if not states:return None
        # An absent key denotes the parameter/zero entry definition, not an
        # unreachable path. Keep it when only some predecessors write a local.
        return {k:frozenset().union(*(read(state,k)for state in states))
                for k in set().union(*states)}
    def read(state,local):return state.get(local,frozenset({('entry',local)}))
    def walk(rows,state,labels):
        for row in rows:
            if state is None:return None
            op=row[0]
            if op==0x20 and id(row)not in ignored_reads:uses[id(row)]=(row[1],uses.get(id(row),(row[1],frozenset()))[1]|read(state,row[1]))
            elif op in (0x21,0x22):state=dict(state);state[row[1]]=frozenset({id(row)})
            elif op==0x02:
                label=dict(kind=0x02,states=[]);after=walk(row[1],dict(state),labels+[label]);state=join([after]+label['states'])
            elif op==0x03:
                entry=dict(state);label=dict(kind=0x03,states=[])
                for _ in range(64):
                    label['states']=[];after=walk(row[1],dict(entry),labels+[label])
                    widened=join([entry]+label['states'])
                    if widened==entry:break
                    entry=widened
                else:raise ValueError('Object IR loop reaching definitions did not converge')
                state=after
            elif op==0x04:
                label=dict(kind=0x04,states=[])
                yes=walk(row[1],dict(state),labels+[label]);no=walk(row[2],dict(state),labels+[label])
                state=join([yes,no]+label['states'])
            elif op in (0x0c,0x0d,0x0e):
                for depth in (list(row[1])+[row[2]]if op==0x0e else[row[1]]):
                    if depth>len(labels):raise ValueError('Object IR branch depth outside function')
                    if depth<len(labels):labels[-1-depth]['states'].append(dict(state))
                if op!=0x0d:state=None
            elif op in (0x0f,0x00):state=None
        return state
    walk(nodes,{},[])
    parent={}
    def find(x):
        parent.setdefault(x,x)
        while parent[x]!=x:parent[x]=parent[parent[x]];x=parent[x]
        return x
    def union(a,b):parent[find(a)]=find(b)
    def collect(rows):
        for row in rows:
            if row[0]in (0x21,0x22):find(id(row))
            elif row[0]in (0x02,0x03,0x04):collect(row[1]);collect(row[2])
    collect(nodes)
    for site,(local,defs) in uses.items():
        defs=list(defs);find(defs[0])
        for d in defs[1:]:union(defs[0],d)
    webs={};use_web={};def_web={};local_of={}
    for site,(local,defs) in uses.items():
        for d in defs:local_of[d]=local
    def register(d,local):
        w=find(d);webs.setdefault(w,dict(local=local,defs=set()))['defs'].add(d);return w
    def label_defs(rows):
        for row in rows:
            if row[0]in (0x21,0x22):def_web[id(row)]=register(id(row),row[1])
            elif row[0]in (0x02,0x03,0x04):label_defs(row[1]);label_defs(row[2])
    label_defs(nodes)
    for site,(local,defs) in uses.items():
        for d in defs:register(d,local)
        use_web[site]=find(next(iter(defs)))
    for w in webs.values():w['defs']={('entry'if isinstance(d,tuple)else d)for d in w['defs']}
    # Web ids must be stable across re-decoded attempts (typing retries): renumber each web by
    # the preorder position of its first instruction instead of object identities.
    pos={};scopes={}
    def number(rows,scope=()):
        for row in rows:
            pos[id(row)]=len(pos);scopes[id(row)]=scope
            if row[0]in (0x02,0x03,0x04):
                number(row[1],scope+((pos[id(row)],0),));number(row[2],scope+((pos[id(row)],1),))
            elif row[0]==0x100:
                for case in row[1]:number(case)
    number(nodes)
    for site,w in use_web.items():
        for d in webs[w]['defs']-{'entry'} if len(webs[w]['defs'])==1 else ():
            scope=scopes[d]
            if scopes[site][:len(scope)]!=scope:webs[w]['crossesScope']=True
    first={}
    for site,w in list(use_web.items())+list(def_web.items()):first[w]=min(first.get(w,1<<60),pos.get(site,1<<59))
    canon={w:('web',first.get(w,1<<60),webs[w]['local'])for w in webs}
    use_web={k:canon[w]for k,w in use_web.items()};def_web={k:canon[w]for k,w in def_web.items()}
    webs={canon[w]:dict(v,defs={d if d=='entry'else ('def',pos.get(d,-1))for d in v['defs']},reads={},writes={})for w,v in webs.items()}
    for site,(_,defs)in uses.items():
        webs[use_web[site]]['reads'][site]={('entry'if isinstance(d,tuple)else('def',pos[d]))for d in defs}
    for site,w in def_web.items():webs[w]['writes'][site]=('def',pos[site])
    return use_web,def_web,webs


class _RetryLocalType(Exception):
    def __init__(self,index,declaration):
        self.index,self.declaration=index,declaration


def lower(body, fields, parameters, result, **options):
    """Lower with proven if/else shapes first; retry control-flow gaps as labelled blocks."""
    if options.pop('force_definition_webs',False):
        if not options.get('object_abi')or options.get('diagnostic'):raise ValueError('Definition-web recheck requires complete object lowering')
        lifted=_lower_with_definition_webs(body,fields,parameters,result,options,options.pop('definition_web_types',None))
        lifted['stateIR']['definitionWebRetry']=True
        return lifted
    if options.get('diagnostic'):
        try:first=_lower(body,fields,parameters,result,**options)
        except ValueError as error:first=dict(kind='diagnostic',blockers=[dict(reason=str(error),instruction=None)])
        if not options.get('object_abi') or not any(b['reason']in CONTROL_FLOW_GAPS for b in first['blockers']):return first
        known={}
        for _ in range(64):
            try:
                checked=_lower(body,fields,parameters,result,general=True,local_types_known=dict(known),**options)
                if not options.get('partial') and not checked['blockers']:checked['definitionWebTypes']=dict(known)
                return checked
            except ValueError as error:return dict(kind='diagnostic',blockers=[dict(reason=str(error),instruction=None)])
            except _RetryLocalType as retry:
                if known.get(retry.index)==retry.declaration:return dict(kind='diagnostic',blockers=[dict(reason='Object IR control-flow local type differs',instruction=None)])
                known[retry.index]=retry.declaration
        return first
    try:return _lower(body,fields,parameters,result,**options)
    except ValueError as error:
        if not options.get('object_abi') or str(error)not in CONTROL_FLOW_GAPS:raise
    return _lower_with_definition_webs(body,fields,parameters,result,options)


def _lower_with_definition_webs(body,fields,parameters,result,options,initial_types=None):
    known=dict(initial_types or {})
    for _ in range(64):
        try:return _lower(body,fields,parameters,result,general=True,local_types_known=dict(known),**options)
        except _RetryLocalType as retry:
            if known.get(retry.index)==retry.declaration:raise ValueError('Object IR control-flow local type differs')
            known[retry.index]=retry.declaration
    raise ValueError('Object IR control-flow local typing budget exceeded')


def _lower(body, fields, parameters, result, *, general=False, local_types_known=None, static=False, calls=None, initializer=None, resolve_usage=None, object_abi=False, static_fields=None, owner_type=None, call_signatures=None, owner_index=None, receiver_compatible=None,class_initializers=None,reference_layout=None,allocators=None,allocation_facts=None,generic_calls=None,array_element=None,invoker=None,virtual_target=None,inlined_read=None,method_group=None,trivial_constructor=None,generic_constructor=None,runtime_check=None,rgctx_call=None,base_constructor_of=None,field_initializers_allowed=False,diagnostic=False,partial=False,function_signature=None,value_layout=None,inlined_write=None,primitive_types=None,generic_static_type=None,system_type_index=None,value_descriptor=None,constructor_body=None,inlined_methods=None,inline_bodies=None,common_reference=None,constructor_kind=None,reference_assignable=None,target_api=None,closed_reference_layout=None):
    from grea.recovery.code.wasm.wasm_parameter_locations import bind
    parameter_locations=bind(parameters,object_abi)
    code,local_types=instructions(body,state_constants=True,typed_locals=True,object_abi=object_abi)
    if any(p.descriptor['byRef']=='out'for p in parameter_locations.values()) and any(r[0]in (0x02,0x03,0x0c,0x0d,0x0e)for r in code):
        raise ValueError('Object IR out parameter jump assignment requires path proof')
    # The trailing IL2CPP MethodInfo parameter is not a user local.
    hidden=bool(object_abi and result.get('components'));this_index=int(hidden)
    first_local=len(parameters)+(0 if static else 1)+1+int(hidden)
    written_return=set();aliases={};static_fields=static_fields or {};frame=None;frame_written=set();frame_used=set();dispatch_spills={};frame_slots={};frame_read=set();pending_frame_store=None
    local_slots={first_local+i:Value('greaLocal'+str(first_local+i), 'float' if t==0x7d else 'i64' if t==0x7e else 'double' if t==0x7c else 'i32', 'float' if t==0x7d else 'i64' if t==0x7e else 'double' if t==0x7c else 'i32') for i,t in enumerate(local_types)}
    calls=calls or {};dependencies=set();support=set();pending_allocations={};allocation_scopes={};failed_allocations=set();trivial_built={};base_called=[];field_initializers=[];moved_temps=set();blockers=[];gaps=[]
    initialized=[]
    def strip_guard(code):
        # The IL2CPP metadata guard may precede or follow the scratch frame prologue, and LLVM may
        # hoist constant local initializations above it; those stay in the body.
        lead=0
        while lead+2<len(code) and code[lead][0]==0x41 and code[lead+1][0]==0x21 and code[lead+2][0]==0x41 and lead<16:lead+=2
        if lead:
            rest=strip_guard(code[lead:])
            return code[:lead]+rest
        if initialized or not (initializer and code[:1] and code[0][0]==0x41):return code
        from grea.recovery.code.wasm.wasm_state_delegates import call
        flag=code[0][1]
        if code[:4]!=[(0x41,flag),(0x2d,0,0),(0x45,),(0x04,)]:return code
        pos=4;dispatch=call(initializer)
        while pos<len(code) and code[pos][0]==0x41 and code[pos+1:pos+1+len(dispatch)]==dispatch:
            address=code[pos][1]
            if resolve_usage is None:raise ValueError('State IR initializer lacks source usage resolver')
            usage=resolve_usage(address)
            if not object_abi and usage['kind']not in ('type-info','method-definition'):raise ValueError('State IR initialization kind requires separate lowering')
            initialized.append(dict(address=address,usage=usage));pos+=1+len(dispatch)
            if len(initialized)>64:raise ValueError('State IR metadata initializer budget exceeded')
        if not initialized or code[pos:pos+4]!=[(0x41,flag),(0x41,1),(0x3a,0,0),(0x0b,)]:raise ValueError('State IR metadata guard has unproved effects')
        return code[pos+4:]
    if object_abi:
        from grea.recovery.code.wasm.wasm_state_frames import strip_dispatch_register
        code=strip_dispatch_register(code)
    code=strip_guard(code)
    if object_abi:
        from grea.recovery.code.wasm.wasm_state_frames import extract
        code,frame=extract(code)
        code=strip_guard(code)
        if frame:
            if not 0<=frame["local"]<first_local+len(local_types):raise ValueError("Object IR frame local outside source ABI")
            aliases[frame["local"]]=Value("greaFrame","frame","pointer",root=-3,writable_receiver=True,constant=0)
    nodes=tree(code)
    if object_abi:
        from grea.recovery.code.wasm.wasm_metadata_guards import rewrite
        nodes=rewrite(nodes,initializer,resolve_usage,initialized)
    labels=[];targets_hit=set();variables={};assumed=set();web_alias={};alias_declarations={};definition_values={};entry_aliases=dict(aliases)
    ignored_reads={}
    def dead_hidden_reads(rows):
        for i,row in enumerate(rows):
            if row[0]in (0x02,0x03,0x04):dead_hidden_reads(row[1]);dead_hidden_reads(row[2])
            # Only a pure local.get directly consumed as a proven unused hidden
            # argument can be omitted. Loads, calls and other expressions retain
            # their evaluation, even when their eventual result is discarded.
            if row[0]!=0x20 or not 0<=row[1]<first_local+len(local_types):continue
            if i+1<len(rows)and rows[i+1][0]==0x10:key=('direct',rows[i+1][1],0)
            elif i+2<len(rows)and rows[i+1][0]==0x41 and rows[i+2][0]==0x11 and rows[i+2][2]==0:key=('indirect',rows[i+1][1],rows[i+2][1])
            else:continue
            try:target=calls(key)if callable(calls)else calls.get(key)
            except ValueError:continue
            if (target and target.get('methodInfoUnused') and target.get('methodInfoParameter',True)
                and not target.get('genericSpecification') and not target.get('invoker')):
                ignored_reads[id(row)]=target['metadataMethodIndex']
    if general:dead_hidden_reads(nodes)
    use_web,def_web,webs=local_webs(nodes,ignored_reads) if general else ({},{},{})
    web_numbers={w:n for n,w in enumerate(sorted(webs,key=str))}
    def web_kind(w):
        defs=webs[w]['defs']
        if defs=={'entry'}:return 'entry'
        if len(defs)==1:return 'alias'
        return 'variable'
    known_types=local_types_known or {}
    if object_abi and not general:
        from grea.recovery.code.wasm.wasm_state_branches import normalize
        nodes=normalize(nodes)
    used=set();evidence=[];ordinal=0
    assigned_params={r[1]for r in code if r[0]in (0x21,0x22) and r[1]<first_local}
    assigned_locals={r[1]for r in code if r[0]in (0x21,0x22)}
    param_slots={}
    for index in assigned_params:
        if object_abi:continue
        pi=index-(0 if static else 1)
        if not 0<=pi<len(parameters):raise ValueError('State IR receiver or MethodInfo reassignment requires a typed contract')
        p=parameters[pi]
        param_slots[index]=Value('greaParameter'+str(index),p['identity'],p['storage'])
    def describe(v):
        # Stable failure categories: what kind of value reached an unsupported use.
        if v.element is not None:return 'array element'
        if v.interior is not None:return 'interior '+v.identity
        if v.identity in ('owner','frame','returnptr','type-info','static-fields','new-object'):return v.identity
        if v.storage in ('reference','pointer','metadata','pending'):
            if v.source_type_index is not None:return v.storage+' typed definition'
            if v.type and '<'in v.type:return v.storage+' generic instance'
            if v.type and v.type.endswith('[]'):return v.storage+' array'
            return v.storage+(' untyped'if not v.type else' named')
        if v.constant is not None:return v.storage+' constant'
        return v.storage
    def truth(v):
        if v.storage=='bool':return v.text
        if v.storage=='reference':return '!object.ReferenceEquals('+v.text+', null)'
        if v.storage in ('int','uint','enum','i32','char','sbyte','byte','short','ushort'):return '('+integer(v)+' != 0)'
        raise ValueError('State IR condition is not a source i32')
    def integer(v):
        if v.storage=='bool':return '('+v.text+' ? 1 : 0)'
        if v.storage in ('int','uint','enum','i32','char','sbyte','byte','short','ushort'):return 'unchecked((int)('+v.text+'))'
        raise ValueError('State IR numeric operand is not integer: '+describe(v))
    integral_storage=('int','uint','enum','i32','char','sbyte','byte','short','ushort')
    def writable(base):
        # Any managed reference's accessible field may be assigned (C# `other.f = v`);
        # value copies, scratch frames and foreign pointers keep the stricter contract.
        return base.writable_receiver or object_abi and base.storage=='reference' and base.allocation is None
    def location(v,desc):
        # `ref`/`out` argument: an exact, writable field or array element of the parameter type.
        if not writable(v):raise ValueError('Object IR by-ref argument location is not writable')
        if v.parameter_location is not None:
            p=v.parameter_location;pd=p.descriptor
            if v.interior not in (None,0) or (pd['identity'],pd.get('type'))!=(desc['identity'],desc.get('type')):raise ValueError('Object IR by-ref parameter argument type or offset differs')
            # An unassigned out forwarded to another out needs call-completion facts.
            # Do not mark it written while later arguments are still being evaluated.
            p.require_written(frame_written)
            evidence.append(dict(instruction=ordinal,kind='source-parameter-reference',parameter=p.index,byRef=desc['byRef']))
            return v.text
        if v.element is not None:
            e=v.element;ed=array_element(e['array'].type)if array_element else None
            if ed is None or ed.get('readOnly') or not is_array(e['array']) or ELEMENT_SIZES.get(ed['storage'])!=e['factor'] or v.interior!=16:raise ValueError('Object IR by-ref array element address differs')
            if ed['identity']!=desc['identity'] or ed.get('type')!=desc.get('type'):raise ValueError('Object IR by-ref argument type differs')
            evidence.append(dict(instruction=ordinal,kind='array-element-reference',type=e['array'].type,offset=v.interior,factor=e['factor']))
            return e['array'].text+'['+e['index']+']'
        if v.identity=='frame' and object_abi and frame:
            # `out`/`ref` local in the scratch frame: a typed local of the parameter type.
            at=v.constant or 0;size=ELEMENT_SIZES.get(desc.get('storage'))
            if not size or at<0 or at+size>frame['size'] or at%min(size,4) or desc.get('components'):raise ValueError('Object IR by-ref frame local lacks typed bounds')
            known=frame_slots.get(at)
            if known is None:
                # Earlier write-only initialization is dead for `out`; any read or a `ref` keeps them apart.
                if any(at<=w<at+size for w in frame_used) and (desc.get('byRef')!='out' or any(at<=w<at+size for w in frame_read)):raise ValueError('Object IR by-ref frame local overlaps scratch words')
                frame_slots[at]=dict(desc)
            elif (known['identity'],known.get('type'))!=(desc['identity'],desc.get('type')):
                # A constructed closed generic and its metadata signature may
                # spell the same exact type with different raw identity keys.
                # Keep by-ref invariance: both definition and closed type agree.
                if not (known['storage']==desc['storage']=='reference' and known.get('genericDefinitionIndex')is not None and known['genericDefinitionIndex']==desc.get('genericDefinitionIndex') and csharp_type(known['type'])is not None and csharp_type(known['type'])==csharp_type(desc['type'])):raise ValueError('Object IR by-ref frame local type differs')
                frame_slots[at]=dict(desc)
            if desc.get('byRef')=='ref' and at not in frame_written:raise ValueError('Object IR ref frame local read before definite write')
            frame_written.add(at);return 'greaSlot'+str(at)
        if v.interior is None:raise ValueError('Object IR by-ref argument is not a proven field address')
        base=v
        if base.members is None and reference_layout and base.source_type_index is not None:base=replace(base,members=reference_layout(base.source_type_index),root=-4)
        m=(base.members or {}).get(v.interior)
        if m is None:raise ValueError('Object IR by-ref argument is not a proven field address')
        if m['identity']!=desc['identity'] or m.get('type')!=desc.get('type'):raise ValueError('Object IR by-ref argument type differs')
        if m.get('accessViaSourceSetter') or m.get('readOnly'):raise ValueError('Object IR by-ref argument is not a field')
        if base.identity=='static-fields' and m.get('sourceFieldVisibility',6)!=6 and owner_index!=m.get('declaringTypeIndex'):raise ValueError('Inlined nonpublic static field requires proven original accessor')
        root=v.interior if base.root is None else base.root
        if root>=0:used.add(root)
        return base.text+'.@'+m['target']
    def fits_parameter(v,p):
        # Static-type admissibility of a stack value for a declared parameter (no conversion emitted here).
        if v.interior is not None or v.allocation is not None or p.get('byRef') or p.get('components'):return False
        if v.identity==p.get('identity'):return True
        if p.get('scalarAbiField'):return fits_parameter(v,p['scalarAbiField'])
        ps=p.get('storage')
        if ps in integral_storage+('bool',):return v.storage in integral_storage+('bool',)
        if ps in ('float','double'):return v.storage==ps
        if ps in ('long','ulong'):return v.storage in ('i64','long','ulong')
        if ps=='reference':
            if v.storage=='i32' and v.constant==0:return True
            if v.storage!='reference':return False
            if p.get('type')=='object' or p.get('interface'):return True
            if v.type and p.get('type') and csharp_type(v.type)==csharp_type(p['type']):return True
            return bool(receiver_compatible and v.source_type_index is not None and p.get('typeDefinitionIndex')is not None and receiver_compatible(v.source_type_index,p['typeDefinitionIndex']))
        return False
    def as_field_initializers(lines):
        temps={};uses={};result=[];assigned=set()
        for line in lines:
            m=re.fullmatch(r'var (grea\w+) = (.+);',line) or re.fullmatch(r'this\.@(\w+) = (.+);',line)
            if not m:raise ValueError('Object IR pre-base statement is not a field initializer')
            expr=m[2]
            for name in re.findall(r'\bgrea\w+',expr):
                if name not in temps or uses.get(name):raise ValueError('Object IR field initializer temporary is not single-use')
                uses[name]=1;expr=re.sub(r'\b'+name+r'\b',lambda _:temps[name],expr)
            if re.search(r'\bthis\b|(?<![\w.])@\w+|\bgrea\w+',expr):raise ValueError('Object IR field initializer reads instance, parameter or local state')
            if line.startswith('var '):temps[m[1]]=expr if re.fullmatch(r'[\w.@<>, \[\]]+',expr)else'('+expr+')'
            else:
                field=next((f for f in fields.values()if f.get('target')==m[1]),None)
                if field is None or m[1]in assigned:raise ValueError('Object IR field initializer target is not a unique owner field')
                assigned.add(m[1]);result.append(dict(name=m[1],expression=expr))
        if set(temps)-set(uses) or not result:raise ValueError('Object IR field initializer leaves an unused evaluation')
        moved_temps.update(temps)
        return result
    def can_use_current_receiver(c,v):
        return bool(c.get('receiverUnused')and not static and owner_index is not None and c.get('receiverTypeIndex')==owner_index and not c.get('virtual')and not c.get('invoker')and not c.get('constructor')and v.storage=='reference'and v.interior is None and v.allocation is None)
    def unused_reference_argument(c,n,v,p):
        # Only wasm32 references with a proved dead entry parameter. Preserve
        # the earlier operand evaluation; pending objects/pointers cannot escape.
        return bool(object_abi and n in c.get('unusedReferenceParameters',[])and not c.get('invoker')and not c.get('constructor')and p['storage']=='reference'and not p.get('byRef')and v.interior is None and v.allocation is None and v.element is None and v.storage in ('reference','i32','int','uint','enum','bool','char','sbyte','byte','short','ushort'))
    def prefilter_folded(target,stack):
        kept=[]
        for choice,declaring,callee_static,count in target['foldedLazy']:
            depth=count+2-int(callee_static)   # receiver (instance), parameters, MethodInfo
            if len(stack)<depth:continue
            if not callee_static:
                v=stack[-depth]
                if not(not static and owner_index==declaring)and (v.storage!='reference' or v.source_type_index is None or not (receiver_compatible and receiver_compatible(v.source_type_index,declaring))):continue
            kept.append(choice)
            if len(kept)>64:raise ValueError('State IR call target is not uniquely bound to source metadata: callee function shared by several methods (receiver admits too many)')
        built=[t for t in (target['bind'](c)for c in kept)if t]
        if not built:raise ValueError('State IR call target is not uniquely bound to source metadata: callee function shared by several methods (receiver admits none of '+str(target['foldedIdentities'])+')')
        return built
    def slot_type(v):
        # C# type of a value stored into an untyped scratch-frame offset (floats keep scratch words).
        # Constants keep the scratch-word path (zero-filled struct components are read back as floats).
        if v.interior is not None or v.allocation is not None or v.constant is not None or v.identity in ('opaque','frame','returnptr'):return None
        if v.storage=='i32':return dict(identity='int',storage='int',type='int')
        if v.storage in ('int','uint','bool','char','byte','sbyte','short','ushort'):return dict(identity=v.identity,storage=v.storage,type=v.type or v.storage)
        if v.storage=='enum' and v.type:return dict(identity=v.identity,storage='enum',type=v.type,typeDefinitionIndex=v.source_type_index)
        if v.storage=='reference' and v.type:return dict(identity=v.identity,storage='reference',type=v.type,typeDefinitionIndex=v.source_type_index,genericDefinitionIndex=v.generic_definition,genericArguments=v.generic_arguments)
        return None
    def same_rows(callee,caller):
        if len(callee)!=len(caller):return False
        for a,b in zip(callee,caller):
            if a[0]!=b[0]:return False
            if a[0]in (0x02,0x03,0x04):
                if not (same_rows(a[1],b[1])and same_rows(a[2],b[2])):return False
            elif tuple(a)!=tuple(b):return False
        return True
    def inline_at(receiver,local,index,rows,after_tee=False):
        # A parameterless method body inlined at this read of `local` (this -> local), proven by an
        # access the caller could not write directly (filtered by the binder).
        if receiver.interior is not None or receiver.allocation is not None:return None
        matches=[]
        for c in inline_bodies(receiver.source_type_index):
            if after_tee:c=dict(c,nodes=[(0x22,-1)]+c['nodes'][1:])   # callee `this` read = the tee (sentinel)
            width=len(c['nodes']);count=len(c.get('parameters',[]));mapping={};result_local=None
            if not match_call(c['nodes'],rows[index:index+width],local,count,mapping):
                # The callee returns a temporary; the caller may keep that value in its own local.
                last=c['nodes'][-1];mapping={}
                if not(c['result']['identity']!='void' and last[0]==0x20 and last[1]>count and match_call(c['nodes'][:-1],rows[index:index+width-1],local,count,mapping)):continue
                result_local=mapping.get(('l',last[1]));width-=1
                if result_local is None:continue
            args=[inline_argument(mapping.get(k))for k in range(1,count+1)]
            if None in args:continue
            matches.append((dict(c,arguments=args,resultLocal=result_local),width))
        if not matches:return None
        longest=max(w for _,w in matches);best=[c for c,w in matches if w==longest]
        if len({c['metadataMethodIndex']for c in best})!=1:return None
        if not receiver_compatible or not receiver_compatible(receiver.source_type_index,best[0]['receiverTypeIndex']):return None
        return best[0],longest
    def inlined_call(base,row,index,rows):
        # Receiver on the stack, then a parameterless method's tail verbatim: a call to that method.
        if not inlined_methods or base.storage!='reference' or base.source_type_index is None or base.interior is not None or base.allocation is not None:return None
        if row[0]in (0x02,0x03,0x04):return None
        matches=[c for c in inlined_methods(base.source_type_index,tuple(row))if same_rows(c['nodes'],rows[index:index+len(c['nodes'])])]
        if not matches:return None
        longest=max(len(c['nodes'])for c in matches);best=[c for c in matches if len(c['nodes'])==longest]
        if len({c['metadataMethodIndex']for c in best})!=1:return None
        if not receiver_compatible or not receiver_compatible(base.source_type_index,best[0]['receiverTypeIndex']):return None
        return best[0],longest
    def match_call(callee,caller,local,count,mapping):
        # Like match_inlined; callee parameters 1..count map consistently to a caller constant or local.
        if len(callee)!=len(caller):return False
        for a,b in zip(callee,caller):
            if a[0]in (0x02,0x03,0x04):
                if a[0]!=b[0] or not (match_call(a[1],b[1],local,count,mapping) and match_call(a[2],b[2],local,count,mapping)):return False
            elif a[0]==0x20 and 1<=a[1]<=count:
                operand=('local',b[1])if b[0]==0x20 else ('const',tuple(b))if b[0]in (0x41,0x42,0x43)else None
                if operand is None or mapping.setdefault(a[1],operand)!=operand:return False
            elif a[0]!=b[0]:return False
            elif a[0]==0x22 and a[1]==-1:
                if tuple(b)!=(0x22,local):return False
            elif a[0]in (0x20,0x21,0x22):
                want=local if a[1]==0 else mapping.setdefault(('l',a[1]),b[1])
                if b[1]!=want or a[1]!=0 and b[1]==local:return False
                if a[1]!=0 and sum(1 for k,v in mapping.items()if isinstance(k,tuple)and v==b[1])>1:return False
            elif tuple(a)!=tuple(b):return False
        return True
    def bind_local_result(local,region,result,out):
        # The skipped region's last writes to `local` hold the call result afterwards.
        if not general:
            aliases[local]=result;return
        def defs(rows):
            for r in rows:
                if r[0]in (0x21,0x22) and r[1]==local:yield r
                elif r[0]in (0x02,0x03,0x04):yield from defs(r[1]);yield from defs(r[2])
        webs_hit={def_web[id(r)]for r in defs(region)if id(r)in def_web}
        if not webs_hit:raise ValueError('Object IR inlined result local has no definition')
        for w in webs_hit:
            if web_kind(w)=='alias':
                web_alias[w]=bind_alias(w,result,out,'greaAlias'+str(ordinal)+'_'+str(web_numbers[w]))if webs[w].get('crossesScope')else result
            else:
                d=declare(w,result);out.append(d['name']+' = '+assign(w,d,result)+';')
                for r in defs(region):
                    if def_web.get(id(r))==w:remember_definition(w,webs[w]['writes'][id(r)],result,d)
    def inline_argument(operand):
        # Caller constant, `this`, or an unmodified caller parameter.
        if operand is None:return None
        kind,item=operand
        if kind=='const':
            op,value=item
            if op==0x41:return Value(str(value),'i32','i32',constant=value)
            if op==0x43:return Value('System.BitConverter.Int32BitsToSingle(unchecked((int)0x%08Xu))'%value,'float','float')
            return None
        if item==this_index and not static:return Value('this','owner','reference',fields,type=owner_type,source_type_index=owner_index)
        i=item-(0 if static else 1)-int(hidden)
        if item>=first_local or not 0<=i<len(parameters) or item in assigned_locals:return None
        p=parameters[i]
        if object_abi and p.get('scalarAbiField'):return entry_value(item)
        return Value('@'+p['name'].lstrip('@'),p['identity'],p['storage'],root=-5,type=p.get('type'),source_type_index=p.get('typeDefinitionIndex'))
    def match_inlined(callee,caller,local,mapping):
        # Instruction-exact match of an inlined body: callee local 0 is `local`, other callee locals
        # map one-to-one onto caller locals; everything else (constants, calls, offsets) is identical.
        if len(callee)!=len(caller):return False
        for a,b in zip(callee,caller):
            if a[0]!=b[0]:return False
            if a[0]in (0x02,0x03,0x04):
                if not (match_inlined(a[1],b[1],local,mapping) and match_inlined(a[2],b[2],local,mapping)):return False
            elif a[0]in (0x20,0x21,0x22):
                want=local if a[1]==0 else mapping.setdefault(a[1],b[1])
                if b[1]!=want or a[1]!=0 and b[1]==local or a[1]!=0 and sum(v==b[1]for v in mapping.values())>1:return False
            elif tuple(a)!=tuple(b):return False
        return True
    def choose_folded(candidates,stack):
        # Identical bodies merged by Binaryen (static and instance alike): the static types of the
        # receiver and arguments on the stack must admit exactly one declaration.
        fits=[]
        for c in candidates:
            if c.get('invoker') or c.get('constructor') and c['static']:continue
            if c.get('constructor') and base_constructor_of is not None and c.get('receiverTypeIndex')==base_constructor_of and not c['parameters']:
                at=len(stack)-1-(1 if c.get('methodInfoParameter',True)else 0)
                if at>=0 and stack[at].text=='this':fits.append(c)
                continue
            mi=1 if c.get('methodInfoParameter',True)else 0;n=len(c['parameters']);depth=n+mi+(0 if c['static']else 1)
            if len(stack)<depth or c['result'].get('components'):continue
            values=stack[len(stack)-depth:len(stack)-mi]
            if not c['static']:
                v=values.pop(0)
                if c.get('constructor'):
                    if not (v.storage=='pending' and v.source_type_index is not None and v.source_type_index==c.get('receiverTypeIndex')):continue
                elif v.storage!='reference' or v.interior is not None:continue
                elif not (c.get('tableAliasEvidence',{}).get('nominal') and v.identity==c.get('receiverIdentity') or c.get('receiverTypeName') and v.type and csharp_type(v.type)==c['receiverTypeName'] or v.source_type_index is not None and receiver_compatible and receiver_compatible(v.source_type_index,c.get('receiverTypeIndex')) or can_use_current_receiver(c,v)):continue
            if all(fits_parameter(v,p)or unused_reference_argument(c,n,v,p)for n,(v,p)in enumerate(zip(values,c['parameters']))):fits.append(c)
        # The original slot remains the first identity evidence if admissible.
        nominal=[c for c in fits if c.get('tableAliasEvidence',{}).get('nominal')]
        if nominal:fits=nominal
        if len(fits)>1 and len({(c['name'],c['static'],tuple(p.get('type')for p in c['parameters']))for c in fits})==1 and receiver_compatible and not fits[0]['static']:
            # Same-signature declarations along one inheritance chain (hiding): C# lookup on the
            # static receiver type binds the most derived one, and the bodies are identical.
            derived=[c for c in fits if all(receiver_compatible(c['receiverTypeIndex'],o['receiverTypeIndex'])for o in fits)]
            if len(derived)==1:fits=derived
        if len(fits)!=1:raise ValueError('State IR call target is not uniquely bound to source metadata: callee function shared by several methods (types admit '+str(len(fits))+' of '+str(len(candidates))+')')
        evidence.append(dict(instruction=ordinal,kind='folded-callee-selected-by-types',metadataMethodIndex=fits[0]['metadataMethodIndex'],identities=len(candidates)))
        if fits[0].get('tableAliasEvidence'):evidence.append(dict(instruction=ordinal,kind='original-table-function-alias',metadataMethodIndex=fits[0]['metadataMethodIndex'],**fits[0]['tableAliasEvidence']))
        return fits[0]
    def delegate_target(receiver,info):
        # IL2CPP: new D(target, (intptr_t)Method_RuntimeMethod_var) for C# `new D(x.Method)`.
        if info.identity!='method-info' or info.method_usage is not None or info.constant is None or not method_group:raise ValueError('Object IR delegate target is not a bound method definition')
        mg=method_group(info.constant);dependencies.add(mg['metadataMethodIndex'])
        evidence.append(dict(instruction=ordinal,kind='delegate-target',metadataMethodIndex=mg['metadataMethodIndex']))
        if mg['static']:
            if not (receiver.storage=='i32' and receiver.constant==0):raise ValueError('Object IR static delegate target has a receiver')
            return mg['owner']+'.@'+mg['name']
        if receiver.storage!='reference' or receiver.interior is not None or receiver.allocation is not None:raise ValueError('Object IR delegate receiver is not a managed reference')
        # A static layout's `owner` identity is relative to that layout, not
        # this method. Keep the actual loaded TypeDef through aliases/captures;
        # otherwise a cached closure is mistaken for the caller's `this`.
        actual=receiver.source_type_index
        if actual is None and receiver.identity=='owner' and receiver.text=='this':actual=owner_index
        if actual is None or not (receiver_compatible and receiver_compatible(actual,mg['declaringType'])):raise ValueError('Object IR delegate receiver type differs')
        if mg['virtual'] and not mg['sealed']:
            # ldftn on a virtual method without ldvirtftn is C# `base.M`.
            if receiver.text!='this' or mg['declaringType']==owner_index:raise ValueError('Object IR direct virtual delegate target requires base proof')
            return 'base.@'+mg['name']
        return receiver.text+'.@'+mg['name']
    def value_location(v,desc):
        # Text of the value-type location an address denotes (frame local, field or element).
        if v.identity=='frame' and frame:
            at=v.constant or 0;slot=frame_slots.get(at)
            if slot is None and desc['storage']in ('int','uint','long','ulong'):
                size=8 if desc['storage']in ('long','ulong')else 4
                if all(at+n in frame_written and at+n in frame_used for n in range(0,size,4)):
                    bits=read_bits(v,0)
                    if size==8:bits='((ulong)('+bits+') | ((ulong)('+read_bits(v,4)+') << 32))'
                    return 'unchecked(('+desc['type']+')('+bits+'))'
            if slot is None or at not in frame_written:raise ValueError('Object IR value receiver is not a written typed local')
            if slot['identity']!=desc['identity']:raise ValueError('Object IR value receiver type differs')
            return 'greaSlot'+str(at)
        return location(v,dict(desc,byRef='ref'))
    def cast(v,desc):
        if desc.get('byRef'):return desc['byRef']+' '+location(v,desc)
        if v.interior is not None:raise ValueError('Object IR field address used as a value requires by-ref lowering')
        if object_abi and desc.get('components') and v.storage=='pointer':
            if v.identity not in ('frame','returnptr'):raise ValueError('Object IR struct argument lacks typed scratch address')
            values={at:read_component(v,at,component)for at,component in sorted(desc['components'].items())}
            return record_initializer(desc,values)
        if v.identity==desc['identity']:return v.text
        if object_abi and desc.get('scalarAbiField'):
            f=desc['scalarAbiField']
            return 'new '+desc['type']+' { @'+f['target']+' = '+cast(v,f)+' }'
        if v.storage==desc.get('storage')=='reference' and v.type and desc.get('type') and csharp_type(v.type)==csharp_type(desc['type']) and (v.type.endswith('[]')or'<'in v.type) and v.interior is None and v.allocation is None:return v.text
        if v.storage==desc.get('storage')=='reference'and receiver_compatible and v.source_type_index is not None and receiver_compatible(v.source_type_index,desc.get('typeDefinitionIndex')):return v.text
        if v.storage==desc.get('storage')=='reference'and reference_assignable and reference_assignable(dict(identity=v.identity,type=v.type,typeDefinitionIndex=v.source_type_index,genericDefinitionIndex=v.generic_definition,genericArguments=v.generic_arguments),desc):
            evidence.append(dict(instruction=ordinal,kind='closed-reference-conversion',fromType=v.type,toType=desc.get('type')))
            return v.text
        if v.storage in ('i64','long','ulong') and desc.get('storage') in ('long','ulong'):
            return 'unchecked(('+desc['type']+')('+v.text+'))'
        if v.storage in ('i32','char','sbyte','byte','short','ushort'):
            if desc['storage']in ('int','uint','enum','char','sbyte','byte','short','ushort'):return 'unchecked(('+desc['type']+')('+v.text+'))'
            if desc['storage']=='bool':return '('+v.text+' != 0)'
            if desc['storage']=='reference'and v.constant==0:return 'null'
        if object_abi and v.storage=='reference'==desc.get('storage') and v.interior is None and v.allocation is None and desc.get('type')in ('object','System.Object'):
            # Other class/interface conversions require the source ancestry
            # proof above; an interface flag alone proves no assignability.
            evidence.append(dict(instruction=ordinal,kind='implicit-reference-conversion',fromType=v.type,toType=desc.get('type')))
            return v.text
        if object_abi and v.storage in integral_storage+('bool',) and v.interior is None:
            # IL keeps these as int32 bits; the source spelled an explicit cast
            # (Roslyn folds `b ? 1 : 0` to the bool itself).
            if desc.get('storage')in integral_storage:return 'unchecked(('+desc['type']+')('+integer(v)+'))'
            if desc.get('storage')=='bool':return '('+integer(v)+' != 0)'
        raise ValueError('State IR value/target identities differ: '+describe(v)+' -> '+str(desc.get('storage'))+(' generic'if desc.get('type')and'<'in desc['type']else'')+(' ['+str(v.type)+' -> '+str(desc.get('type'))+']'if v.storage=='reference'else''))
    def wide(v):
        if v.storage not in ('i64','long','ulong'):raise ValueError('State IR numeric operand is not i64')
        return 'unchecked((ulong)('+v.text+'))'
    def is_array(v):
        return v.storage in ('reference','pointer') and v.element is None and bool(v.type) and v.type.endswith('[]') and v.identity not in ('type-info','static-fields','frame')
    def is_string(v):
        return v.storage in ('reference','pointer') and v.element is None and v.type=='string' and v.identity not in ('type-info','static-fields','frame')
    def is_sequence(v):return is_array(v) or is_string(v)
    def element_desc(array):
        if array.type=='string':return STRING_CHAR
        return array_element(array.type)if array_element else None
    def element_access(array,index,factor,at,op,align,store):
        desc=element_desc(array);data=12 if array.type=='string'else 16
        if desc is None:raise ValueError('Object IR array element type unavailable: '+str(array.type))
        if store and desc.get('readOnly'):raise ValueError('Object IR store into an immutable string')
        size=ELEMENT_SIZES.get(desc['storage'])
        if size is None or factor!=size or at!=data:raise ValueError('Object IR array element address differs from element size')
        return field_at({data:desc},data,op,align,store=store),-4,array.text+'['+index+']'
    def closed_field(base,offset,op,align,store):
        if not closed_reference_layout or base.storage!='reference':return None
        ti=base.generic_definition if base.generic_definition is not None else base.source_type_index
        if ti is None:return None
        layout=closed_reference_layout(ti,base.generic_arguments if base.generic_definition is not None else [])
        if offset not in layout:return None
        return field(replace(base,members={offset:layout[offset]},interior=None,root=-4),offset,op,align,store)
    def field(base,offset,op,align,store=False):
        if base.parameter_location is not None:
            p=base.parameter_location;desc=p.access(offset+(base.interior or 0),op,align,store,frame_written)
            evidence.append(dict(instruction=ordinal,kind='source-parameter-write'if store else'source-parameter-read',parameter=p.index,byRef=p.descriptor['byRef'],type=desc['type']))
            return desc,-5,base.text
        if base.element is not None:
            e=base.element
            return element_access(e['array'],e['index'],e['factor'],offset+(base.interior or 0),op,align,store)
        if is_sequence(base):
            at=offset+(base.interior or 0);data=12 if base.type=='string'else 16
            if at>=data:
                desc=element_desc(base)
                size=ELEMENT_SIZES.get(desc['storage'])if desc else None
                if not size or (at-data)%size:raise ValueError('Object IR constant array element offset differs from element size')
                return element_access(replace(base,interior=None),str((at-data)//size),size,data,op,align,store)
            if base.members is None and base.interior is None:base=replace(base,members=STRING_LENGTH if base.type=='string'else ARRAY_LENGTH,root=-4)
        if base.members is None and reference_layout and base.storage=='reference' and base.source_type_index is not None:
            base=replace(base,members=reference_layout(base.source_type_index),root=-4)
        if base.identity=="frame" and ((base.constant or 0)+offset)in frame_slots:
            at=(base.constant or 0)+offset;slot=frame_slots[at]
            if not store and op==0x2a and align==2 and slot.get('storage')in ('int','uint'):
                # Bit-reinterpreting read of an integer local (the scratch-word semantics).
                if at not in frame_written:raise ValueError("Object IR frame read precedes definite write")
                return dict(identity='float',storage='float',type='float'),-3,'System.BitConverter.Int32BitsToSingle(unchecked((int)greaSlot'+str(at)+'))'
            f=field_at({at:slot},at,op,align,store=store)
            if not store and at not in frame_written:raise ValueError("Object IR frame read precedes definite write")
            if store:frame_written.add(at)
            return f,-3,'greaSlot'+str(at)
        if base.identity=="frame" and store and op not in (0x38,) and pending_frame_store is not None and frame:
            at=(base.constant or 0)+offset;desc=pending_frame_store
            size=ELEMENT_SIZES.get(desc.get('storage'))
            memory=MEMORY.get(desc.get('storage'))
            if size and memory and memory[2]==op and at>=0 and at+size<=frame['size'] and not any(at<=w<at+size for w in frame_used) and not any(s<at+size and at<s+ELEMENT_SIZES.get(d['storage'],4)for s,d in frame_slots.items()):
                frame_slots[at]=dict(desc);frame_written.add(at)
                return frame_slots[at],-3,'greaSlot'+str(at)
        if base.identity=="frame":
            at=(base.constant or 0)+offset
            if any(s<=at<s+ELEMENT_SIZES.get(d['storage'],4)for s,d in frame_slots.items()):raise ValueError("Object IR frame access inside a typed local")
            if not frame or at<0 or at+4>frame["size"] or at%4 or align!=2 or op not in (0x2a,0x38):raise ValueError("Object IR frame access lacks typed bounds")
            if not store and at not in frame_written:raise ValueError("Object IR frame read precedes definite write")
            if store:frame_written.add(at)
            else:frame_read.add(at)
            frame_used.add(at)
            return dict(identity="float",storage="float",type="float"),-3,"greaFrameWord"+str(at)
        if base.interior is not None:offset+=base.interior
        if base.members is None and not store and inlined_read and base.storage=='reference' and base.generic_definition is not None and base.generic_arguments and base.interior is None:
            got=inlined_read(None,offset,op,align,(base.generic_definition,base.generic_arguments))
            if got:
                evidence.append(dict(instruction=ordinal,kind='inlined-accessor',offset=offset,**got['inlinedAccessor']));dependencies.add(got['inlinedAccessor']['metadataMethodIndex'])
                return got,-4,base.text+'.@'+got['target']
        if base.members is None:
            got=closed_field(base,offset,op,align,store)
            if got:return got
            raise ValueError('State IR field receiver lacks proved layout: '+describe(base)+' ['+str(base.type)+'+'+str(offset)+']')
        selected=offset;member=base.members.get(offset)
        if object_abi and value_layout and (member is None or member.get('storage')=='struct' and not member.get('components')):
            # Inside a struct-typed field: descend into the value type's own layout (`this.pos.x`).
            # The containing member is the nearest field at or before the offset (fields never overlap).
            holders=[(at,f)for at,f in base.members.items()if at<=offset]
            if holders:
                at,f=max(holders,key=lambda h:h[0])
                inner=value_layout(f['typeDefinitionIndex'])if f.get('storage')=='struct' and f.get('typeDefinitionIndex')is not None else None
                if inner and not f.get('components'):
                    if base.identity=='static-fields'and f.get('sourceFieldVisibility',6)!=6 and owner_index!=f.get('declaringTypeIndex'):
                        proof=f.get('accessViaSourceGetter')
                        if store or not proof:raise ValueError('Inlined nonpublic static field requires proven original accessor')
                        dependencies.add(proof['metadataMethodIndex']);evidence.append(dict(instruction=ordinal,kind='inlined-static-getter',**proof))
                        f=dict(f,target=proof['property'])
                    nested=Value(base.text+'.@'+f['target'],f['identity'],'struct',inner,root=at if base.root is None else base.root,writable_receiver=base.writable_receiver,type=f.get('type'),source_type_index=f['typeDefinitionIndex'])
                    mark=len(evidence)
                    try:
                        found=field(nested,offset-at,op,align,store)
                        if base.root is None:used.add(at)
                        return found
                    except ValueError:
                        # Past the value's accessible members: keep the pre-existing resolution path.
                        del evidence[mark:]
        if member is None and not (object_abi and any(offset-at in f.get('components',{})for at,f in base.members.items())):
            if store and inlined_write and base.storage=='reference' and base.source_type_index is not None and base.interior is None:
                got=inlined_write(base.source_type_index,offset,op,align)
                if got:
                    evidence.append(dict(instruction=ordinal,kind='inlined-accessor',offset=offset,**got['inlinedAccessor']));dependencies.add(got['inlinedAccessor']['metadataMethodIndex'])
                    return got,-4,base.text+'.@'+got['target']
            if not store and inlined_read and base.storage=='reference' and base.source_type_index is not None and base.interior is None:
                got=inlined_read(base.source_type_index,offset,op,align)
                if got:
                    evidence.append(dict(instruction=ordinal,kind='inlined-accessor',offset=offset,**got['inlinedAccessor']));dependencies.add(got['inlinedAccessor']['metadataMethodIndex'])
                    return got,-4,base.text+'.@'+got['target']
            got=closed_field(base,offset,op,align,store)
            if got:return got
            raise ValueError('Unproved source field offset: '+describe(base)+(' (empty layout)'if not base.members else'')+' ['+str(base.type)+'+'+str(offset)+(' store'if store else'')+']')
        if object_abi and (member is None or member['storage']=='struct'):
            choices=[(at,f,offset-at)for at,f in base.members.items()if offset-at in f.get('components',{})]
            if len(choices)==1:
                selected,outer,inner=choices[0]
                if base.identity=='static-fields'and outer.get('sourceFieldVisibility',6)!=6 and owner_index!=outer.get('declaringTypeIndex'):
                    proof=outer.get('accessViaSourceGetter')
                    if store or not proof:raise ValueError('Inlined nonpublic static field requires proven original accessor')
                    dependencies.add(proof['metadataMethodIndex']);evidence.append(dict(instruction=ordinal,kind='inlined-static-getter',**proof))
                    outer=dict(outer,target=proof['property'])
                member=dict(outer['components'][inner],target=outer['target']+'.@'+outer['components'][inner]['target']);f=field_at({offset:member},offset,op,align,store=store)
            else:f=field_at(base.members,offset,op,align,store=store)
        else:f=field_at(base.members,offset,op,align,store=store)
        if base.identity=='static-fields' and f.get('sourceFieldVisibility',6)!=6 and owner_index!=f.get('declaringTypeIndex'):
            proof=f.get('accessViaSourceGetter')
            if store or not proof:raise ValueError('Inlined nonpublic static field requires proven original accessor')
            dependencies.add(proof['metadataMethodIndex']);evidence.append(dict(instruction=ordinal,kind='inlined-static-getter',**proof))
            f=dict(f,target=proof['property'])
        if not store and f.get('accessViaSourceSetter'):raise ValueError('State IR property read requires separate getter proof')
        if store and f.get('readOnly'):raise ValueError('Object IR store to read-only runtime field')
        if store and f.get('sourceFieldReadonly')and not (f.get('declaringTypeIndex')==owner_index and (base.text=='this'and constructor_kind=='.ctor' or base.identity=='static-fields'and constructor_kind=='.cctor')):raise ValueError('Object IR readonly field store lacks declaring constructor proof')
        if f.get('targetApiAdapter'):evidence.append(dict(instruction=ordinal,kind='target-api-field',**f['targetApiAdapter']))
        root=selected if base.root is None else base.root
        if root>=0:used.add(root)
        if store and root==-1:written_return.add(offset)
        receiver=base.text
        if f.get('closedGenericField'):
            evidence.append(dict(instruction=ordinal,kind='closed-generic-field',**f['closedGenericField']))
            receiver='(('+f['fieldReceiverType']+')'+receiver+')'
        return f,root,receiver+'.@'+f['target']
    def word(base,offset,store=False):
        if offset%4:raise ValueError('Object IR packed word is not aligned to its source component')
        try:return field(base,offset,0x38 if store else 0x2a,2,store)
        except ValueError as error:
            if base.identity=='frame':raise
            result=field(base,offset,0x36 if store else 0x28,2,store)
            if result[0]['storage']not in ('int','uint','i32'):raise ValueError('Object IR packed words cannot erase reference identity')from error
            return result
    def read_bits(base,offset):
        f,_,text=word(base,offset)
        return 'unchecked((uint)System.BitConverter.SingleToInt32Bits('+text+'))'if f['storage']=='float'else'unchecked((uint)('+text+'))'
    def store_bits(base,offset,text):
        if not writable(base):raise ValueError('Object IR packed store receiver is not writable')
        f,_,dest=word(base,offset,True)
        value='System.BitConverter.Int32BitsToSingle(unchecked((int)('+text+')))'if f['storage']=='float'else'unchecked(('+f['type']+')('+text+'))'
        return dest+' = '+value+';'
    def read_component(base,offset,component):
        op,align,_=MEMORY[component['storage']]
        try:f,_,text=field(base,offset,op,align)
        except ValueError:
            if base.identity!='frame':raise
            lo=read_bits(base,offset)
            if component['storage']in ('long','ulong','double'):
                hi=read_bits(base,offset+4);bits='((ulong)('+lo+') | ((ulong)('+hi+') << 32))'
                return 'System.BitConverter.Int64BitsToDouble(unchecked((long)('+bits+')))'if component['storage']=='double'else'unchecked(('+component['type']+')('+bits+'))'
            if component['storage']in ('int','uint'):return 'unchecked(('+component['type']+')('+lo+'))'
            raise
        if f['identity']!=component['identity']:raise ValueError('Object IR struct argument component differs')
        return text
    def write_component(base,offset,component,text):
        _,align,op=MEMORY[component['storage']]
        try:f,_,dest=field(base,offset,op,align,True)
        except ValueError:
            if base.identity!='frame':raise
            if component['storage']in ('long','ulong','double'):
                bits='unchecked((ulong)('+('System.BitConverter.DoubleToInt64Bits('+text+')'if component['storage']=='double'else text)+'))'
                return [store_bits(base,offset,bits),store_bits(base,offset+4,'('+bits+' >> 32)')]
            if component['storage']in ('int','uint'):return [store_bits(base,offset,'unchecked((uint)('+text+'))')]
            raise
        if f['identity']!=component['identity']:raise ValueError('Object IR struct return component identity differs')
        return [dest+' = '+text+';']
    def reads(nodes):
        found=set()
        for row in nodes:
            if row[0]==0x20:found.add(row[1])
            elif row[0]in (0x02,0x03,0x04):found.update(reads(row[1]));found.update(reads(row[2]))
            elif row[0]==0x100:
                for case in row[1]:found.update(reads(case))
        return found
    integral=('int','uint','enum','i32','char','sbyte','byte','short','ushort')
    names={'i32':'int','i64':'ulong','int':'int','uint':'uint','float':'float','double':'double','bool':'bool','char':'char','sbyte':'sbyte','byte':'byte','short':'short','ushort':'ushort','long':'long','ulong':'ulong','string':'string'}
    def declaration_of(v):
        if v.storage in ('pointer','metadata','pending')or v.storage=='struct':raise ValueError('Object IR control-flow local holds a non-value pointer')
        typename=v.type or names.get(v.storage)
        if not typename:raise ValueError('Object IR local merge lacks managed type')
        return dict(identity=v.identity,storage=v.storage,type=typename,members=v.members,typeDefinitionIndex=v.source_type_index,genericDefinitionIndex=v.generic_definition,genericArguments=v.generic_arguments)
    def entry_value(index):
        if index in entry_aliases:return entry_aliases[index]
        if hidden and index==0:return Value('greaResult','returnptr','pointer',result['components'],root=-1,writable_receiver=True)
        if index in local_slots:return replace(local_slots[index],constant=0)
        if index==this_index and not static:return Value('this','owner','reference',fields,writable_receiver=True,type=owner_type,source_type_index=owner_index)
        i=index-(0 if static else 1)-int(hidden)
        if not 0<=i<len(parameters):raise ValueError('State IR reads an unbound local or MethodInfo')
        p=parameters[i]
        if i in parameter_locations:return Value('@'+p['name'].lstrip('@'),'parameter-address','pointer',root=-5,writable_receiver=True,type=p.get('type'),parameter_location=parameter_locations[i])
        if object_abi and p.get('scalarAbiField'):
            f=p['scalarAbiField']
            return Value('@'+p['name'].lstrip('@')+'.@'+f['target'],f['identity'],f['storage'],type=f['type'])
        return Value('@'+p['name'].lstrip('@'),p['identity'],p['storage'],fields if p['identity']=='owner'else p.get('components'),root=-5,type=p.get('type'),source_type_index=p.get('typeDefinitionIndex'),generic_definition=p.get('genericDefinitionIndex'),generic_arguments=p.get('genericArguments'),delegate=p.get('delegateContract'),reference_key=('parameter',index))
    def bind_alias(w,v,out,name):
        if v.storage=='pointer'and v.interior is not None and webs[w].get('crossesScope'):
            facts=allocation_facts(v.source_type_index)if allocation_facts and v.source_type_index is not None else None
            if v.element is not None or not v.type or not facts or facts['valueType']:
                raise ValueError('Object IR interior address crosses scope without a managed reference root')
            # Keep the managed object alive at the original address calculation;
            # a field address itself has no standalone C# variable declaration.
            alias_declarations[name]=v.type
            out.append(name+' = '+v.text+';')
            return replace(v,text=name)
        if v.storage in ('pointer','metadata','pending'):return v
        if webs[w].get('crossesScope'):
            # Only the declaration moves. Evaluate and assign at the original
            # instruction, including each loop iteration. No invented initial
            # value: the compiler must prove this single definition dominates.
            alias_declarations[name]=declaration_of(v)['type']
            out.append(name+' = '+v.text+';')
        else:out.append('var '+name+' = '+v.text+';')
        return replace(v,text=name)
    def remember_definition(index,origin,v,d=None):
        if d is None:definition_values[index,origin]=v;return v
        text='(('+v.type+')'+d['name']+')'if v.storage=='reference' and v.type and v.type!=d['type']else d['name']
        value=replace(v,text=text);definition_values[index,origin]=value;return value
    def declare(index,v):
        # index is a web id; its wasm local decides parameter/zero entry values.
        if index not in variables:
            local=webs[index]['local'];entry='entry'in webs[index]['defs']
            if index in known_types:d=dict(known_types[index])
            elif entry and local<first_local:
                if local==this_index and not static:
                    if owner_type is None or owner_index is None:raise ValueError('Object IR receiver or MethodInfo reassignment requires a typed contract')
                    d=dict(declaration_of(entry_value(local)),initial='this')
                    variables[index]=dict(d,name='greaVar'+str(local)+'_'+str(web_numbers[index]));return variables[index]
                i=local-(0 if static else 1)-int(hidden)
                if not 0<=i<len(parameters) or (local==this_index and not static):raise ValueError('Object IR receiver or MethodInfo reassignment requires a typed contract')
                p=parameters[i];d=dict(identity=p['identity'],storage=p['storage'],type=p.get('type')or names.get(p['storage']),members=p.get('components'),typeDefinitionIndex=p.get('typeDefinitionIndex'),genericDefinitionIndex=p.get('genericDefinitionIndex'),genericArguments=p.get('genericArguments'),initial='@'+p['name'].lstrip('@'))
                if object_abi and p.get('scalarAbiField'):d=dict(declaration_of(entry_value(local)),initial=entry_value(local).text)
                if not d['type']:raise ValueError('Object IR local merge lacks managed type')
            elif diagnostic and v is not None and v.identity=='opaque':
                kind={'i32':'int','i64':'ulong','float':'float','double':'double'}.get(v.storage,'int') if partial else 'int'
                d=dict(identity=kind,storage=kind,type=kind);assumed.add(index)
            elif v is None:
                if not entry:raise ValueError('Object IR variable read precedes every definition')
                # Wasm locals start at zero; LLVM drops the explicit source initializer.
                d=dict(identity='int',storage='int',type='int');assumed.add(index)
            else:d=declaration_of(v)
            variables[index]=dict(d,name='greaVar'+str(local)+'_'+str(web_numbers[index]))
        return variables[index]
    def assign(index,d,v):
        if diagnostic and v.identity=='opaque':
            if not partial:return 'greaGap'
            # Keep the typed throwing expression; if this web expects a managed
            # reference (or another incompatible type), report a cascade instead.
            if v.storage==d['storage'] and v.storage in ('float','double'):return v.text
            return cast(v,d)
        if v.interior is not None:raise ValueError('Object IR field address used as a value requires by-ref lowering')
        if v.identity==d['identity']:return v.text
        if d['storage']in integral and v.storage in integral+('bool',) and d['storage']!='enum':return 'unchecked(('+d['type']+')('+integer(v)+'))'
        if d['storage']in ('i64','long','ulong')and v.storage in ('i64','long','ulong'):return 'unchecked(('+d['type']+')('+wide(v)+'))'
        if d['storage']=='float'==v.storage or d['storage']=='double'==v.storage:return v.text
        try:return cast(v,d)
        except ValueError:
            if common_reference and d['storage']==v.storage=='reference':
                joined=common_reference(d,declaration_of(v))
                if joined and joined.get('type')!=d['type']:
                    if d.get('initial'):joined=dict(joined,initial=d['initial'])
                    raise _RetryLocalType(index,joined)
            if index in assumed:raise _RetryLocalType(index,declaration_of(v))
            raise ValueError('Object IR control-flow local type differs')
    def jump(depth):
        if depth>=len(labels):
            if depth!=len(labels):raise ValueError('Object IR branch depth outside function')
            if hidden:
                if set(result['components'])!=written_return:raise ValueError('Object IR incomplete hidden return')
                return 'return greaResult;'
            if result['identity']!='void':raise ValueError('Object IR value-returning branch needs operand proof')
            return 'return;'
        kind,name=labels[-1-depth];targets_hit.add(name)
        return 'goto '+name+('_start;'if kind==0x03 else'_end;')
    LOADS={0x28:0x7f,0x29:0x7e,0x2a:0x7d,0x2b:0x7c,0x2c:0x7f,0x2d:0x7f,0x2e:0x7f,0x2f:0x7f,0x30:0x7e,0x31:0x7e,0x32:0x7e,0x33:0x7e,0x34:0x7e,0x35:0x7e}
    def wasm_effect(op,args):
        """(pops, result types) of one WASM instruction; None for structured control."""
        if op in LOADS:return 1,[LOADS[op]]
        if 0x36<=op<=0x3e:return 2,[]
        if op in (0x41,0x42,0x43,0x44):return 0,[{0x41:0x7f,0x42:0x7e,0x43:0x7d,0x44:0x7c}[op]]
        if op==0x20:return 0,[0x7f]
        if op==0x21:return 1,[]
        if op==0x22:return 1,[0x7f]
        if op==0x23:return 0,[0x7f]
        if op==0x24:return 1,[]
        if op==0x1a:return 1,[]
        if op==0x1b:return 3,[0x7f]
        if op in (0x45,0x50):return 1,[0x7f]
        if 0x46<=op<=0x4f or 0x51<=op<=0x66:return 2,[0x7f]
        if op in (0x67,0x68,0x69):return 1,[0x7f]
        if 0x6a<=op<=0x78:return 2,[0x7f]
        if op in (0x79,0x7a,0x7b):return 1,[0x7e]
        if 0x7c<=op<=0x8a:return 2,[0x7e]
        if 0x8b<=op<=0x91:return 1,[0x7d]
        if 0x92<=op<=0x98:return 2,[0x7d]
        if 0x99<=op<=0x9f:return 1,[0x7c]
        if 0xa0<=op<=0xa6:return 2,[0x7c]
        if 0xa7<=op<=0xbf:return 1,[{0xa7:0x7f,0xa8:0x7f,0xa9:0x7f,0xaa:0x7f,0xab:0x7f,0xbc:0x7f,0xbd:0x7e,0xbe:0x7d,0xbf:0x7c}.get(op,0x7e if op in (0xac,0xad,0xae,0xaf,0xb0,0xb1)else 0x7d if op in (0xb2,0xb3,0xb4,0xb5,0xb6)else 0x7c)]
        if op in (0xc0,0xc1):return 1,[0x7f]
        if op in (0xc2,0xc3,0xc4):return 1,[0x7e]
        if op==0x10:
            sig=function_signature(args[0])if function_signature else None
            return (len(sig['params']),list(sig['results']))if sig else None
        if op==0x11:
            sig=(call_signatures or {}).get(args[0])
            return (len(sig['params'])+1,list(sig['results']))if sig else None
        if op==0x0d:return 1,[]
        if op==0x0f:return (0 if hidden or result['identity']=='void'else 1),[]
        if op in (0x04,0x0e,0x100):return 1,[]
        return None
    def f64(v):
        if v.storage!='double':raise ValueError('State IR f64 operand differs: '+describe(v))
        return v.text
    def f32(v):
        if v.storage!='float':raise ValueError('State IR f32 operand differs: '+describe(v))
        return v.text
    def numeric_extra(op,args,stack):
        # Exact C# forms of the remaining WASM MVP numeric instructions.
        if op==0x44:return Value('System.BitConverter.Int64BitsToDouble(unchecked((long)0x%016XUL))'%args[0],'double','double')
        if op in (0x6d,0x6e,0x6f,0x70,0x77,0x78):
            b=integer(stack.pop());a=integer(stack.pop())
            if op in (0x6e,0x70):return Value('unchecked((int)(unchecked((uint)('+a+')) '+('/'if op==0x6e else'%')+' unchecked((uint)('+b+'))))','i32','i32')
            if op in (0x77,0x78):
                # C# masks uint shift counts to five bits, including zero and negative counts.
                left,right=('<<','>>')if op==0x77 else('>>','<<')
                return Value('unchecked((int)((unchecked((uint)('+a+')) '+left+' ('+b+')) | (unchecked((uint)('+a+')) '+right+' (-('+b+')))))','i32','i32')
            return Value('('+a+' '+('/'if op==0x6d else'%')+' '+b+')','i32','i32')
        if op in (0x7f,0x80,0x81,0x82,0x89,0x8a):
            b=wide(stack.pop());a=wide(stack.pop())
            if op in (0x7f,0x81):return Value('unchecked((ulong)(unchecked((long)('+a+')) '+('/'if op==0x7f else'%')+' unchecked((long)('+b+'))))','i64','i64')
            if op in (0x80,0x82):return Value('('+a+' '+('/'if op==0x80 else'%')+' '+b+')','i64','i64')
            return Value('System.Numerics.BitOperations.'+('RotateLeft'if op==0x89 else'RotateRight')+'('+a+', unchecked((int)('+b+')))','i64','i64')
        if op in (0x67,0x68,0x69):
            a=integer(stack.pop());fn={0x67:'LeadingZeroCount',0x68:'TrailingZeroCount',0x69:'PopCount'}[op]
            return Value('System.Numerics.BitOperations.'+fn+'(unchecked((uint)('+a+')))','i32','i32')
        if op in (0x79,0x7a,0x7b):
            a=wide(stack.pop());fn={0x79:'LeadingZeroCount',0x7a:'TrailingZeroCount',0x7b:'PopCount'}[op]
            return Value('unchecked((ulong)System.Numerics.BitOperations.'+fn+'('+a+'))','i64','i64')
        if op in (0x8d,0x8e,0x8f,0x90):
            a=f32(stack.pop());fn={0x8d:'Ceiling',0x8e:'Floor',0x8f:'Truncate'}.get(op)
            return Value(('System.MathF.'+fn+'('+a+')')if fn else'System.MathF.Round('+a+', System.MidpointRounding.ToEven)','float','float')
        if op in (0x96,0x97,0x98):
            b=f32(stack.pop());a=f32(stack.pop())
            return Value('System.MathF.'+{0x96:'Min',0x97:'Max',0x98:'CopySign'}[op]+'('+a+', '+b+')','float','float')
        if 0x61<=op<=0x66:
            b=f64(stack.pop());a=f64(stack.pop())
            return Value('('+a+' '+{0x61:'==',0x62:'!=',0x63:'<',0x64:'>',0x65:'<=',0x66:'>='}[op]+' '+b+')','bool','bool')
        if 0x99<=op<=0x9f:
            a=f64(stack.pop())
            text={0x99:'System.Math.Abs('+a+')',0x9a:'(-'+a+')',0x9b:'System.Math.Ceiling('+a+')',0x9c:'System.Math.Floor('+a+')',0x9d:'System.Math.Truncate('+a+')',
                  0x9e:'System.Math.Round('+a+', System.MidpointRounding.ToEven)',0x9f:'System.Math.Sqrt('+a+')'}[op]
            return Value(text,'double','double')
        if 0xa0<=op<=0xa6:
            b=f64(stack.pop());a=f64(stack.pop())
            if op>=0xa4:return Value('System.Math.'+{0xa4:'Min',0xa5:'Max',0xa6:'CopySign'}[op]+'('+a+', '+b+')','double','double')
            temp='greaStateValue'+str(ordinal);return Value('('+a+' '+{0xa0:'+',0xa1:'-',0xa2:'*',0xa3:'/'}[op]+' '+b+')','double','double')
        if op in (0xa8,0xa9,0xaa,0xab):
            v=stack.pop();a=f32(v)if op in (0xa8,0xa9)else f64(v)
            return Value('unchecked((int)('+a+'))'if op in (0xa8,0xaa)else'unchecked((int)(uint)('+a+'))','i32','i32')
        if op in (0xae,0xaf,0xb0,0xb1):
            v=stack.pop();a=f32(v)if op in (0xae,0xaf)else f64(v)
            return Value('unchecked((ulong)(long)('+a+'))'if op in (0xae,0xb0)else'unchecked((ulong)('+a+'))','i64','i64')
        if op in (0xb4,0xb5):
            a=wide(stack.pop());return Value('((float)'+('unchecked((long)('+a+'))'if op==0xb4 else a)+')','float','float')
        if op==0xb6:return Value('((float)'+f64(stack.pop())+')','float','float')
        if op in (0xb7,0xb8):
            a=integer(stack.pop());return Value('((double)'+(a if op==0xb7 else'unchecked((uint)('+a+'))')+')','double','double')
        if op in (0xb9,0xba):
            a=wide(stack.pop());return Value('((double)'+('unchecked((long)('+a+'))'if op==0xb9 else a)+')','double','double')
        if op==0xbb:return Value('((double)'+f32(stack.pop())+')','double','double')
        if op==0xbc:return Value('System.BitConverter.SingleToInt32Bits('+f32(stack.pop())+')','i32','i32')
        if op==0xbd:return Value('unchecked((ulong)System.BitConverter.DoubleToInt64Bits('+f64(stack.pop())+'))','i64','i64')
        if op==0xbe:return Value('System.BitConverter.Int32BitsToSingle('+integer(stack.pop())+')','float','float')
        if op==0xbf:return Value('System.BitConverter.Int64BitsToDouble(unchecked((long)('+wide(stack.pop())+')))','double','double')
        if op in (0xc0,0xc1):
            a=integer(stack.pop());return Value('((int)unchecked(('+('sbyte'if op==0xc0 else'short')+')('+a+')))','i32','i32')
        if op in (0xc2,0xc3,0xc4):
            a=wide(stack.pop());return Value('unchecked((ulong)(long)('+{0xc2:'sbyte',0xc3:'short',0xc4:'int'}[op]+')('+a+'))','i64','i64')
        raise ValueError('State IR unsupported instruction '+hex(op))
    def seq(nodes,stack,live_after=frozenset()):
        nonlocal ordinal, written_return, frame_written, pending_frame_store
        out=[];returned=False
        skip_rows=0;skip_at={}
        for node_index,row in enumerate(nodes):
            if node_index in skip_at:skip_rows+=skip_at.pop(node_index)
            if skip_rows:
                skip_rows-=1;continue
            op,*args=row;ordinal+=1
            if returned:
                if general:break
                if diagnostic:
                    blockers.append(dict(reason='State IR unreachable tail requires separate control-flow proof',instruction=ordinal));break
                raise ValueError('State IR unreachable tail requires separate control-flow proof')
            snapshot=list(stack)
            try:
                if op==0x20 and id(row)in ignored_reads:
                    stack.append(Value('0','i32','i32',constant=0))
                    evidence.append(dict(instruction=ordinal,kind='unused-hidden-local-read',local=args[0],metadataMethodIndex=ignored_reads[id(row)]))
                elif op==0x20 and general and web_kind(use_web[id(row)])=='alias':
                    v=web_alias.get(use_web[id(row)])
                    if v is None:raise ValueError('Object IR local read precedes its single definition')
                    if v.storage in ('pointer','metadata','pending'):stack.append(v)
                    else:
                        temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+v.text+';');stack.append(replace(v,text=temp))
                elif op==0x20 and general and web_kind(use_web[id(row)])=='variable':
                    index=use_web[id(row)];origins=webs[index]['reads'][id(row)];v=None
                    if origins=={'entry'}:v=entry_value(args[0])
                    elif len(origins)==1:
                        exact=definition_values.get((index,next(iter(origins))))
                        if exact and exact.storage in ('reference','pointer','metadata','pending'):v=exact
                    if v is not None:
                        if v.storage in ('pointer','metadata','pending')or origins=={'entry'} and args[0]<first_local:stack.append(v)
                        else:
                            temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+v.text+';');stack.append(replace(v,text=temp))
                        evidence.append(dict(instruction=ordinal,kind='single-reaching-definition',local=args[0],sourceIdentity=v.identity))
                    else:
                        reaching=[definition_values.get((index,o))for o in origins]
                        if any(v and v.storage=='pending'for v in reaching):raise ValueError('Object IR pending allocation crosses a merge before construction')
                        if any(v and v.storage in ('pointer','metadata')for v in reaching):raise ValueError('Object IR symbolic local crosses an unproved merge')
                        d=declare(index,None)
                        temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+d['name']+';')
                        stack.append(Value(temp,d['identity'],d['storage'],d.get('members'),type=d['type'],source_type_index=d.get('typeDefinitionIndex'),generic_definition=d.get('genericDefinitionIndex'),generic_arguments=d.get('genericArguments')))
                elif op==0x20:
                    index=args[0]
                    if object_abi and index in aliases:
                        v=aliases[index]
                        if v.storage in ('pointer','metadata','pending'):stack.append(v)
                        else:
                            temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+v.text+';');stack.append(replace(v,text=temp))
                    elif hidden and index==0:stack.append(Value('greaResult','returnptr','pointer',result['components'],root=-1,writable_receiver=True))
                    elif index in local_slots:
                        v=local_slots[index];temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+v.text+';');stack.append(Value(temp,v.identity,v.storage))
                    elif index in param_slots:
                        v=param_slots[index];temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+v.text+';');stack.append(Value(temp,v.identity,v.storage))
                    elif index==this_index and not static:stack.append(Value('this','owner','reference',fields,writable_receiver=True,type=owner_type,source_type_index=owner_index))
                    else:
                        i=index-(0 if static else 1)-int(hidden)
                        if not 0<=i<len(parameters):raise ValueError('State IR reads an unbound local or MethodInfo')
                        stack.append(entry_value(index))
                elif op in (0x21,0x22) and general and web_kind(def_web[id(row)])=='alias':
                    v=stack.pop();w=def_web[id(row)]
                    web_alias[w]=bind_alias(w,v,out,'greaAlias'+str(ordinal))
                    evidence.append(dict(instruction=ordinal,kind='typed-local-write',local=args[0],sourceIdentity=v.identity))
                    if op==0x22:stack.append(web_alias[w])
                elif op in (0x21,0x22) and general:
                    index=def_web[id(row)];v=stack.pop();origin=webs[index]['writes'][id(row)]
                    if v.storage in ('pointer','metadata','pending'):
                        v=bind_alias(index,v,out,'greaAddressBase'+str(ordinal))
                        remember_definition(index,origin,v)
                        if op==0x22:stack.append(v)
                        evidence.append(dict(instruction=ordinal,kind='symbolic-local-write',local=args[0],sourceIdentity=v.identity))
                        continue
                    d=declare(index,v)
                    out.append(d['name']+' = '+assign(index,d,v)+';')
                    exact=remember_definition(index,origin,v,d)
                    evidence.append(dict(instruction=ordinal,kind='typed-variable-write',local=index,variable=d['name']))
                    if op==0x22:
                        temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+d['name']+';')
                        if v.storage=='reference':stack.append(replace(exact,text='(('+v.type+')'+temp+')'if v.type and v.type!=d['type']else temp))
                        else:stack.append(Value(temp,d['identity'],d['storage'],d.get('members'),type=d['type'],source_type_index=d.get('typeDefinitionIndex'),generic_definition=d.get('genericDefinitionIndex'),generic_arguments=d.get('genericArguments')))
                elif op in (0x21,0x22):
                    index=args[0];v=stack.pop()
                    if object_abi:
                        if index<0 or index>=first_local+len(local_types):raise ValueError('Object IR local outside source ABI')
                        if v.storage in ('pointer','metadata','pending'):aliases[index]=v
                        else:
                            temp='greaAlias'+str(ordinal);out.append('var '+temp+' = '+v.text+';');aliases[index]=replace(v,text=temp)
                        evidence.append(dict(instruction=ordinal,kind='typed-local-write',local=index,sourceIdentity=v.identity))
                        if op==0x22:stack.append(aliases[index])
                        continue
                    if index not in local_slots and index not in param_slots:raise ValueError('State IR parameter or MethodInfo reassignment requires a typed contract')
                    target=(local_slots|param_slots)[index]
                    if index in param_slots:
                        pi=index-(0 if static else 1);value=cast(v,parameters[pi])
                    elif target.storage in ('float','double'):
                        if v.storage!=target.storage:raise ValueError('State IR float local assignment type differs')
                        value=v.text
                    else:value=integer(v)
                    out.append(target.text+' = '+value+';')
                    evidence.append(dict(instruction=ordinal,kind='local-write',local=index,wasmType=target.storage))
                    if op==0x22:
                        temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+target.text+';');stack.append(Value(temp,target.identity,target.storage))
                elif object_abi and op==0x24 and args==[3]:
                    v=stack.pop()
                    if not v.dispatch or v.dispatch['offset']!=12:raise ValueError('Object IR transient dispatch spill is not a delegate pointer')
                    dispatch_spills[3]=v
                elif object_abi and op==0x23 and args==[3]:
                    if 3 not in dispatch_spills:raise ValueError('Object IR transient dispatch spill is unbound')
                    stack.append(dispatch_spills.pop(3))
                elif op==0x1a:
                    if stack.pop().storage=='pending':raise ValueError('Object IR allocation is discarded before its constructor')
                elif op==0x1b:
                    condition=truth(stack.pop());no=stack.pop();yes=stack.pop()
                    if yes.storage in ('pointer','metadata','pending')or no.storage in ('pointer','metadata','pending'):
                        raise ValueError('Object IR symbolic select requires exact location proof')
                    if yes.interior is not None or no.interior is not None:raise ValueError('Object IR field address used as a value requires by-ref lowering')
                    if yes.identity==no.identity:identity,storage=yes.identity,yes.storage;yt,nt=yes.text,no.text
                    elif yes.storage in ('int','uint','enum','i32','bool','char','sbyte','byte','short','ushort') and no.storage in ('int','uint','enum','i32','bool','char','sbyte','byte','short','ushort'):
                        identity=storage='i32';yt,nt=integer(yes),integer(no)
                    elif object_abi and yes.storage==no.storage and yes.storage in ('float','double'):identity=storage=yes.storage;yt,nt=yes.text,no.text
                    elif object_abi and yes.storage in ('i64','long','ulong') and no.storage in ('i64','long','ulong'):identity=storage='i64';yt,nt=wide(yes),wide(no)
                    elif object_abi and {yes.storage,no.storage}=={'reference','i32'} and (no if no.storage=='i32'else yes).constant==0:
                        ref=yes if yes.storage=='reference'else no
                        if ref.interior is not None or ref.allocation is not None:raise ValueError('State IR select operands lack a common source type')
                        identity,storage=ref.identity,'reference';yt=yes.text if yes is ref else'null';nt=no.text if no is ref else'null'
                        if not ref.type:raise ValueError('State IR select operands lack a common source type')
                        yt,nt=(yt,'('+ref.type+')null')if yes is ref else('('+ref.type+')null',nt)
                    elif object_abi and yes.storage==no.storage=='reference' and yes.source_type_index is not None and no.source_type_index is not None and receiver_compatible and (receiver_compatible(yes.source_type_index,no.source_type_index)or receiver_compatible(no.source_type_index,yes.source_type_index)):
                        # The common type is the base of the two (C# needs it explicitly on one arm).
                        base=no if receiver_compatible(yes.source_type_index,no.source_type_index)else yes
                        identity,storage=base.identity,'reference';yt='(('+base.type+')'+yes.text+')';nt='(('+base.type+')'+no.text+')'
                    else:raise ValueError('State IR select operands lack a common source type')
                    typed=[v for v in (yes,no)if v.identity==identity and v.storage==storage]
                    temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+condition+' ? '+yt+' : '+nt+';')
                    stack.append(Value(temp,identity,storage,type=typed[0].type if typed else None,source_type_index=typed[0].source_type_index if typed else None,generic_definition=typed[0].generic_definition if typed else None,generic_arguments=typed[0].generic_arguments if typed else None))
                elif op in (0x10,0x11):
                    forced_target=None
                    if op==0x11:
                        slot=stack.pop()
                        if object_abi and slot.rgctx:
                            # The caller inlined generic method M, whose shared body only forwards to
                            # RGCTX entry k of M's class. Proven forwarding makes this a call to M.
                            if slot.rgctx[0]!='pointer' or args[1]!=0 or not rgctx_call or not call_signatures or args[0]not in call_signatures:raise ValueError('Object IR RGCTX call shape is unproved')
                            _,usage,at=slot.rgctx;n=len(call_signatures[args[0]]['params'])-1
                            info=stack.pop()
                            if not info.rgctx or info.rgctx!=('entry',usage,at) or len(stack)<n:raise ValueError('Object IR RGCTX call MethodInfo differs')
                            values=[stack.pop()for _ in range(n)][::-1]
                            bound=rgctx_call(usage,at,n,call_signatures[args[0]])
                            tail=bound.get('tail')or[]
                            if tail:
                                following=[tuple(r)for r in nodes[node_index+1:node_index+1+len(tail)]]
                                if following!=[tuple(r)for r in tail]:raise ValueError('Object IR RGCTX caller lacks the inlined result tail')
                                skip_rows+=len(tail)
                            mapped={}
                            for v,(kind,item) in zip(values,bound['pushes']):
                                if kind=='const':
                                    if v.storage!='i32' or v.constant!=item:raise ValueError('Object IR RGCTX forwarded constant differs')
                                elif item in mapped and mapped[item]is not v:raise ValueError('Object IR RGCTX forwarded parameter differs')
                                else:mapped[item]=v
                            if sorted(mapped)!=list(range(bound['parameters'])):raise ValueError('Object IR RGCTX forwarding does not cover the inlined parameters')
                            stack.extend(mapped[i]for i in range(bound['parameters']))
                            stack.append(Value('sourceMethodInfo','method-info','metadata',constant=usage['metadataMethodIndex'],method_usage=usage))
                            evidence.append(dict(instruction=ordinal,kind='inlined-generic-forwarder',metadataMethodIndex=usage['metadataMethodIndex'],rgctxOffset=at,forwarder=bound['evidence']))
                            forced_target=bound['target'];key=('rgctx',usage['metadataMethodIndex'],at)
                        elif object_abi and slot.dispatch:
                            target_receiver=slot.dispatch['receiver'];contract=target_receiver.delegate;info=stack.pop();invoke_parameters=contract.get('parameters',[]);invoke_values=[stack.pop()for _ in invoke_parameters][::-1];receiver=stack.pop()
                            if target_receiver.reference_key is None or args[1]!=0 or slot.dispatch['offset']!=12 or not info.dispatch or not receiver.dispatch or info.dispatch['offset']!=20 or receiver.dispatch['offset']!=32 or any(v.dispatch['receiver'].reference_key!=target_receiver.reference_key for v in (info,receiver)):
                                raise ValueError('Object IR delegate dispatch receiver or layout differs')
                            from grea.recovery.code.wasm.wasm_value_abi import wasm_type
                            ret=contract['result'];hidden_call=bool(ret.get('components'));expected=dict(params=([0x7f]if hidden_call else[])+[0x7f]+[wasm_type(p)for p in invoke_parameters]+[0x7f],results=[]if hidden_call or ret['identity']=='void'else[wasm_type(ret)])
                            if not call_signatures or call_signatures.get(args[0])!=expected:raise ValueError('Object IR delegate invocation ABI differs')
                            address=stack.pop()if hidden_call else None;text=receiver.dispatch['receiver'].text+'('+', '.join(cast(v,p)for v,p in zip(invoke_values,invoke_parameters))+')'
                            if ret['identity']=='void':out.append(text+';')
                            else:
                                temp='greaDelegateResult'+str(ordinal);out.append('var '+temp+' = '+text+';')
                                if hidden_call:
                                    if address.identity not in ('frame','returnptr'):raise ValueError('Object IR delegate result needs typed scratch')
                                    for at,component in sorted(ret['components'].items()):
                                        out.extend(write_component(address,at,component,temp+'.@'+component['target']))
                                elif ret.get('scalarAbiField'):
                                    f=ret['scalarAbiField'];stack.append(Value(temp+'.@'+f['target'],f['identity'],f['storage'],type=f['type']))
                                else:stack.append(Value(temp,ret['identity'],ret['storage'],type=ret.get('type'),source_type_index=ret.get('typeDefinitionIndex'),generic_definition=ret.get('genericDefinitionIndex'),generic_arguments=ret.get('genericArguments'),delegate=ret.get('delegateContract'),reference_key=('result',ordinal)))
                            evidence.append(dict(instruction=ordinal,kind='delegate-invoke',metadataMethodIndex=contract['metadataMethodIndex'],typeDefinitionIndex=contract['typeDefinitionIndex'],layout=contract['layout']))
                            dependencies.add(contract['metadataMethodIndex']);continue
                        elif slot.constant is None or args[1]!=0:raise ValueError('State IR indirect call requires a proved constant table slot')
                        if forced_target is None:key=('indirect',slot.constant,args[0])
                    else:key=('direct',args[0],0)
                    if class_initializers and key in class_initializers:
                        c=stack.pop();binding=class_initializers[key]
                        if c.identity!='type-info'or c.source_type_index not in binding['allowedTypes']:raise ValueError('Class initializer lacks explicitly reviewed source type')
                        # IL2CPP inserts this guard; the original C# relies on the
                        # runtime's implicit static constructor, so no statement is emitted.
                        evidence.append(dict(instruction=ordinal,kind='class-initialization',typeIndex=c.source_type_index,source=binding['sourceHelper'],implicitInSource=True,proof=binding.get('allowedTypesProof','reviewed-type-list')));continue
                    if allocators and key in allocators and allocators[key].get('kind')=='array':
                        length=stack.pop();c=stack.pop();binding=allocators[key]
                        if c.identity!='type-info' or not c.type or not c.type.endswith('[]'):raise ValueError('Object IR array allocation lacks a source array type')
                        base=c.type;rank=0
                        while base.endswith('[]'):base=base[:-2];rank+=1
                        temp='greaArray'+str(ordinal);out.append('var '+temp+' = new '+base+'['+integer(length)+']'+'[]'*(rank-1)+';')
                        stack.append(Value(temp,'array:'+c.type,'reference',type=c.type,reference_key=ordinal))
                        evidence.append(dict(instruction=ordinal,kind='array-allocation',type=c.type,source=binding['sourceHelper']));continue
                    if allocators and key in allocators:
                        c=stack.pop();binding=allocators[key]
                        if c.identity!='type-info' or not c.type:raise ValueError('Object IR allocation lacks a source type')
                        facts=allocation_facts(c.source_type_index)if allocation_facts and c.source_type_index is not None else None
                        if facts is None and allocation_facts and c.generic_definition is not None and c.source_type_index is None:
                            # Closed generic class: `new D<A>(...)` once its constructor binds by method spec.
                            facts=allocation_facts(c.generic_definition)
                            if facts is None or facts['valueType'] or facts['abstract'] or not facts['generic']:raise ValueError('Object IR generic allocation is not a concrete class')
                            v=Value('greaNew'+str(ordinal),'new-object','pending',type=c.type,generic_definition=c.generic_definition,generic_arguments=c.generic_arguments,allocation=dict(instruction=ordinal,source=binding['sourceHelper']))
                            pending_allocations[v.text]=v;allocation_scopes[v.text]=tuple(labels);stack.append(v);continue
                        if facts is None:raise ValueError('Object IR allocation of generic instance requires separate lowering')
                        if facts['valueType']:raise ValueError('Object IR boxing requires separate lowering')
                        if facts['abstract'] or facts['generic']:raise ValueError('Object IR allocation type is not a concrete class')
                        trivial=trivial_constructor(c.source_type_index)if trivial_constructor else None
                        inlined=None
                        if not trivial and constructor_body and node_index+1<len(nodes) and nodes[node_index+1][0]in (0x21,0x22):
                            # The parameterless constructor's body was inlined right after the allocation
                            # is stored: an exact match (this -> that local) is `new T()`.
                            body=constructor_body(c.source_type_index)
                            if body and body['nodes']:
                                width=len(body['nodes']);segment=nodes[node_index+2:node_index+2+width]
                                if len(segment)==width and match_inlined(body['nodes'],segment,nodes[node_index+1][1],{}):
                                    inlined=body;skip_at[node_index+2]=width
                        if inlined:
                            temp='greaObject'+str(ordinal);out.append('var '+temp+' = new '+c.type+'();')
                            stack.append(Value(temp,'owner'if c.source_type_index==owner_index else'18:'+str(c.source_type_index),'reference',type=c.type,source_type_index=c.source_type_index,reference_key=ordinal))
                            dependencies.add(inlined['metadataMethodIndex']);evidence.append(dict(instruction=ordinal,kind='construct-inlined-body',metadataMethodIndex=inlined['metadataMethodIndex'],source=binding['sourceHelper'],constructor=inlined['evidence']));continue
                        if trivial:
                            # The empty parameterless constructor was inlined to nothing.
                            temp='greaObject'+str(ordinal);out.append('var '+temp+' = new '+c.type+'();');trivial_built[ordinal]=(temp,trivial['metadataMethodIndex'])
                            stack.append(Value(temp,trivial['identity'],'reference',type=c.type,source_type_index=c.source_type_index,reference_key=ordinal))
                            dependencies.add(trivial['metadataMethodIndex']);evidence.append(dict(instruction=ordinal,kind='construct-inlined-empty',metadataMethodIndex=trivial['metadataMethodIndex'],source=binding['sourceHelper'],constructor=trivial['evidence']));continue
                        v=Value('greaNew'+str(ordinal),'new-object','pending',type=c.type,source_type_index=c.source_type_index,allocation=dict(instruction=ordinal,source=binding['sourceHelper']))
                        pending_allocations[v.text]=v;allocation_scopes[v.text]=tuple(labels);stack.append(v);continue
                    check=runtime_check(key)if object_abi and runtime_check and forced_target is None else None
                    if check and check['kind']=='array-store-check':
                        # ArrayElementTypeCheck precedes stelem.ref; C# `a[i] = v` performs it implicitly.
                        value=stack.pop();array=stack.pop()
                        if not is_array(array) or array.interior is not None:raise ValueError('Object IR array store check lacks a source array')
                        if not (value.storage=='reference' or value.storage=='i32' and value.constant==0) or value.interior is not None or value.allocation is not None:raise ValueError('Object IR array store check value is not a reference: '+describe(value))
                        evidence.append(dict(instruction=ordinal,kind='array-store-check',implicitInSource=True,source=check['sourceHelper']));continue
                    if check and check['kind']=='box':
                        # Reviewed IL2CPP Box(klass, &value): C# `(object)value` for a value type location.
                        ptr=stack.pop();klass=stack.pop()
                        desc=value_descriptor(klass.source_type_index)if value_descriptor and klass.identity=='type-info' and klass.source_type_index is not None else None
                        if desc is None or desc.get('components') or desc.get('storage')=='struct':raise ValueError('Object IR box type is not a scalar value type')
                        if ptr.identity=='frame' and frame:
                            at=ptr.constant or 0;slot=frame_slots.get(at)
                            if at not in frame_written:raise ValueError('Object IR boxed frame value is not a typed local')
                            if slot is None and at in frame_used and desc.get('storage')in ('int','uint','enum'):
                                # An i32 constant store uses the existing scratch
                                # word representation. Recover its exact bits at
                                # the box call, without moving the earlier store.
                                text='unchecked(('+desc['type']+')System.BitConverter.SingleToInt32Bits(greaFrameWord'+str(at)+'))'
                            elif slot is None:raise ValueError('Object IR boxed frame value is not a typed local')
                            elif slot['identity']==desc['identity']:text='greaSlot'+str(at)
                            elif desc['storage']=='enum' and slot['storage']in ('int','uint'):text='('+desc['type']+')greaSlot'+str(at)
                            else:raise ValueError('Object IR boxed frame value type differs')
                        else:text=location(ptr,dict(desc,byRef='ref'))
                        temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = (object)'+text+';')
                        stack.append(Value(temp,'object','reference',type='object',reference_key=ordinal))
                        evidence.append(dict(instruction=ordinal,kind='box',type=desc.get('type'),source=check['sourceHelper']));continue
                    if check and check['kind']=='get-type':
                        # Reviewed Object.GetType(): Reflection type object of the instance's class.
                        obj=stack.pop()
                        if obj.storage!='reference' or obj.interior is not None or obj.allocation is not None or system_type_index is None:raise ValueError('Object IR GetType operand is not a managed reference')
                        temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+obj.text+'.GetType();')
                        stack.append(Value(temp,'18:'+str(system_type_index),'reference',type='System.Type',source_type_index=system_type_index,reference_key=ordinal))
                        evidence.append(dict(instruction=ordinal,kind='get-type',source=check['sourceHelper']));continue
                    if check and check['kind']=='isinst':
                        klass=stack.pop();obj=stack.pop()
                        if klass.identity!='type-info' or not klass.type:raise ValueError('Object IR isinst lacks a source type')
                        if obj.storage!='reference' or obj.interior is not None or obj.allocation is not None:raise ValueError('Object IR isinst operand is not a managed reference')
                        if klass.source_type_index is not None:
                            facts=allocation_facts(klass.source_type_index)if allocation_facts else None
                            if not facts or facts['valueType']:raise ValueError('Object IR isinst of a value type requires separate lowering')
                            identity='owner'if klass.source_type_index==owner_index else '18:'+str(klass.source_type_index)
                        elif klass.generic_definition is not None and isinstance(klass.generic_arguments,list):
                            facts=allocation_facts(klass.generic_definition)if allocation_facts else None
                            if not facts or facts['valueType']:raise ValueError('Object IR isinst of a value type requires separate lowering')
                            identity='generic:'+klass.type
                        else:raise ValueError('Object IR isinst lacks a source type')
                        temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+obj.text+' as '+klass.type+';')
                        stack.append(Value(temp,identity,'reference',type=klass.type,source_type_index=klass.source_type_index,generic_definition=klass.generic_definition,generic_arguments=klass.generic_arguments,reference_key=ordinal))
                        evidence.append(dict(instruction=ordinal,kind='isinst',type=klass.type,source=check['sourceHelper']));continue
                    info=invoker(key)if object_abi and invoker and forced_target is None else None
                    if forced_target is not None:target=forced_target
                    elif info:
                        # IL2CPP VirtActionInvoker/InterfaceFuncInvoker: (sret?, slot, [itf,] obj, args...).
                        n=len(info['arguments']);operands=n+(3 if info['kind']=='interface'else 2)+int(info['structReturn'])
                        if 'fixedSlot'in info:
                            if info['kind']!='interface' or type(info['fixedSlot'])is not int or not 0<=info['fixedSlot']<65535:raise ValueError('Object IR fixed interface slot is invalid')
                            if len(stack)<operands-1:raise ValueError('Object IR virtual call operands are unbound')
                            # All source operands have already been evaluated.
                            # Reinsert the proven literal before itf/obj/args;
                            # a struct result location stays before the slot.
                            stack.insert(len(stack)-n-2,Value(str(info['fixedSlot']),'i32','i32',constant=info['fixedSlot']))
                        if len(stack)<operands or not virtual_target:raise ValueError('Object IR virtual call operands are unbound')
                        obj=stack[-1-n]
                        if info['kind']=='interface':
                            itf,slot=stack[-2-n],stack[-3-n]
                            if itf.identity!='type-info' or itf.source_type_index is None:raise ValueError('Object IR interface call lacks source interface type')
                            dispatch_type=itf.source_type_index
                        else:slot=stack[-2-n];dispatch_type=obj.source_type_index
                        if slot.storage!='i32' or slot.constant is None:raise ValueError('Object IR virtual call slot is not constant')
                        if dispatch_type is None:raise ValueError('Object IR virtual call receiver lacks a source type: '+describe(obj))
                        target=virtual_target(info,dispatch_type,slot.constant)
                        if 'fixedSlot'in info:evidence.append(dict(instruction=ordinal,kind='fixed-interface-slot',slot=slot.constant,metadataMethodIndex=target['metadataMethodIndex'],source=info['evidence']))
                        if info.get('argumentCopies'):evidence.append(dict(instruction=ordinal,kind='invoker-value-argument-copy',metadataMethodIndex=target['metadataMethodIndex'],parameters=info['argumentCopies'],source=info['evidence']))
                    elif generic_calls and stack and stack[-1].identity=='method-info' and stack[-1].method_usage:
                        target=generic_calls(key,stack[-1].method_usage)
                    else:
                        target=None
                        fresh=[x for x in stack if x.storage=='pending' and (x.generic_definition is not None and isinstance(x.generic_arguments,list) or x.source_type_index is not None)]
                        if object_abi and generic_constructor and fresh:
                            # Constructor with a NULL MethodInfo or no dump RVA (delegates): bind by the fresh object's type.
                            x=fresh[-1]
                            try:target=generic_constructor(key,x.generic_definition,x.generic_arguments)if x.generic_definition is not None else generic_constructor(key,x.source_type_index,None)
                            except ValueError:target=None
                            if target and target.get('delegateConstructor'):
                                count=len(target['callAdapter']['inputSignature']['params'])if target.get('callAdapter')else 4
                                if not (len(stack)>=count and stack[-count] is x):target=None
                        if target is None:target=calls(key) if callable(calls) else calls.get(key)
                    if target is None:raise ValueError('State IR call target is not uniquely bound to source metadata')
                    adapter=target.get('callAdapter')
                    if adapter:
                        n=len(adapter['inputSignature']['params'])
                        if len(stack)<n:raise ValueError('Object IR call adapter input stack differs')
                        operands=stack[len(stack)-n:]if n else[];expanded=[]
                        for a in adapter['arguments']:
                            if 'parameter'in a:expanded.append(operands[a['parameter']])
                            elif a['wasmType']==0x7f:expanded.append(Value(str(a['constant']),'i32','i32',constant=a['constant']))
                            else:expanded.append(Value(str(a['constant']&0xffffffffffffffff)+'UL','i64','i64',constant=a['constant']&0xffffffffffffffff))
                        if n:del stack[-n:]
                        stack.extend(expanded)
                    if target.get('foldedLazy'):target=dict(foldedCandidates=prefilter_folded(target,stack))
                    if target.get('foldedCandidates'):target=choose_folded(target['foldedCandidates'],stack)
                    if adapter:evidence.append(dict(instruction=ordinal,kind='source-call-adapter',metadataMethodIndex=target['metadataMethodIndex'],**adapter))
                    if target['name'].startswith(('add_','remove_')):raise ValueError('Object IR event accessor requires source event identity')
                    method_info_note=None
                    if target.get('invoker'):pass
                    elif target.get('methodInfoParameter',True):
                        info=stack.pop()
                        exact=info.identity=='method-info' and info.constant==target['metadataMethodIndex']
                        if not (info.storage=='i32' and info.constant==0) and not target.get('methodInfoUnused') and not exact:
                            # IL2CPP passes NULL MethodInfo to non-generic definitions; another
                            # side-effect-free value there is LLVM's substitution for a dead argument.
                            if object_abi and not target.get('genericSpecification') and info.storage!='pending' and info.allocation is None:method_info_note='nongeneric-hidden-argument-ignored'
                            else:raise ValueError('State IR call MethodInfo differs from bound source definition: '+describe(info)+('; generic target'if target.get('genericSpecification')else'')+('; spec of another method'if info.identity=='method-info'else''))
                    elif not target.get('forwardedCall')or not target['static']:raise ValueError('Missing exact source forwarding proof')
                    ps=target['parameters'];values=[stack.pop()for _ in ps][::-1]
                    for n,(v,p)in enumerate(zip(values,ps)):
                        if not fits_parameter(v,p)and unused_reference_argument(target,n,v,p):
                            values[n]=Value('default('+p['type']+')',p['identity'],p['storage'],type=p['type'],source_type_index=p.get('typeDefinitionIndex'))
                            evidence.append(dict(instruction=ordinal,kind='unused-reference-argument',metadataMethodIndex=target['metadataMethodIndex'],parameterIndex=n,wasmParameterIndex=n+int(not target['static'])+int(bool(target['result'].get('components'))),discardedType=v.type,discardedIdentity=v.identity,source=target['evidence']))
                    receiver=target['owner']
                    if not target['static']:
                        v=stack.pop()
                        value_receiver=None
                        if object_abi and (v.interior is not None or v.element is not None or v.identity=='frame') and not target.get('constructor') and not target['static'] and value_descriptor:
                            # A value-type method receives the address of its value: the field, element
                            # or frame local itself (`this.pos.Normalize()`, `count.ToString()`).
                            desc=value_descriptor(target.get('receiverTypeIndex'))
                            if desc is None:raise ValueError('Object IR struct field receiver requires by-ref lowering')
                            value_receiver=value_location(v,desc)
                        elif v.interior is not None:raise ValueError('Object IR struct field receiver requires by-ref lowering')
                        fresh=trivial_built.get(v.reference_key)if target.get('constructor')else None
                        if fresh and fresh[1]==target['metadataMethodIndex'] and not ps:
                            trivial_built.pop(v.reference_key);evidence.append(dict(instruction=ordinal,kind='construct-empty-call',metadataMethodIndex=target['metadataMethodIndex']));continue
                        if fresh and v.source_type_index==target.get('receiverTypeIndex'):
                            # Another constructor of a type whose empty `T()` was assumed: move the
                            # declaration (and pure copies of it) here when nothing else used it.
                            name=fresh[0];line='var '+name+' = new '+v.type+'();'
                            if line not in out:raise ValueError('Object IR constructor call after the fresh object escaped')
                            at=out.index(line);names={name};moved=[];kept=[]
                            for l in out[at+1:]:
                                m=re.fullmatch(r'var (\w+) = (\w+);',l)
                                if m and m[2]in names:names.add(m[1]);moved.append(l)
                                elif any(re.search(r'\b'+n+r'\b',l)for n in names):raise ValueError('Object IR constructor call after the fresh object escaped')
                                else:kept.append(l)
                            args_text=', '.join(cast(x,p)for x,p in zip(values,ps))
                            if any(re.search(r'\b'+n+r'\b',args_text)for n in names):raise ValueError('Object IR constructor argument uses the fresh object')
                            out[at:]=kept+['var '+name+' = new '+v.type+'('+args_text+');']+moved
                            trivial_built.pop(v.reference_key)
                            dependencies.add(target['metadataMethodIndex']);evidence.append(dict(instruction=ordinal,kind='construct',metadataMethodIndex=target['metadataMethodIndex'],source=target['evidence']));continue
                        if target.get('constructor') and v.text=='this' and v.storage=='reference' and base_constructor_of is not None and target.get('receiverTypeIndex')==base_constructor_of and not ps:
                            # `: base()` is implicit in C#; only when it is the constructor's first effect
                            # (field initializers before it would run after it if written as statements).
                            if labels or base_called or out and not field_initializers_allowed:raise ValueError('Object IR base constructor call follows other effects')
                            if out:
                                # Statements before `: base()` are C# field initializers (same order).
                                field_initializers.extend(as_field_initializers(out));out.clear()
                            base_called.append(ordinal);evidence.append(dict(instruction=ordinal,kind='implicit-base-constructor',metadataMethodIndex=target['metadataMethodIndex']));continue
                        if target.get('constructor') or v.storage=='pending':
                            if not target.get('constructor') or v.storage!='pending':raise ValueError('Object IR constructor call outside a pending allocation: '+describe(v)+(' this'if v.text=='this'else'')+(' ctor-of '+str(target.get('owner'))if target.get('constructor')else' non-ctor'))
                            # A pending allocation's local definition can dominate a branch
                            # without either constructor dominating its uses. Do not publish
                            # one branch's constructed value into the other branch's locals.
                            if general and allocation_scopes.get(v.text)!=tuple(labels):raise ValueError('Object IR pending construction crosses a control-flow scope')
                            generic_ctor=v.generic_definition is not None and v.generic_definition==target.get('receiverTypeIndex') and csharp_type(v.type)==target.get('receiverTypeName')
                            if not generic_ctor and (v.source_type_index is None or v.source_type_index!=target.get('receiverTypeIndex')):raise ValueError('Object IR constructor type differs from allocation: '+str(v.type)+' vs '+str(target.get('receiverTypeName') or target.get('receiverTypeIndex')))
                            if target.get('delegateConstructor'):args_text=delegate_target(values[0],values[1])
                            else:args_text=', '.join(cast(x,p)for x,p in zip(values,ps))
                            temp='greaObject'+str(ordinal);out.append('var '+temp+' = new '+v.type+'('+args_text+');')
                            built=Value(temp,'generic:'+csharp_type(v.type)if generic_ctor else target.get('receiverIdentity','owner'),'reference',type=v.type,source_type_index=v.source_type_index,reference_key=ordinal,generic_definition=v.generic_definition,generic_arguments=v.generic_arguments)
                            for index,alias in list(aliases.items()):
                                if alias==v:aliases[index]=built
                            for w,alias in list(web_alias.items()):
                                if alias==v:web_alias[w]=bind_alias(w,built,out,'greaAlias'+str(ordinal)+'_'+str(web_numbers[w]))if webs[w].get('crossesScope')else built
                            written=set()
                            for (w,origin),alias in list(definition_values.items()):
                                if alias!=v:continue
                                d=declare(w,built)
                                if w not in written:out.append(d['name']+' = '+assign(w,d,built)+';');written.add(w)
                                remember_definition(w,origin,built,d)
                            for i,item in enumerate(stack):
                                if item==v:stack[i]=built
                            pending_allocations.pop(v.text,None)
                            dependencies.add(target['metadataMethodIndex']);evidence.append(dict(instruction=ordinal,kind='construct',metadataMethodIndex=target['metadataMethodIndex'],allocation=v.allocation,source=target['evidence']));continue
                        if object_abi:
                            generic_receiver=target.get('receiverTypeName') and v.type and csharp_type(v.type)==target['receiverTypeName']
                            closed_receiver=False
                            if not generic_receiver and v.storage=='reference' and v.generic_definition is not None and reference_assignable:
                                wanted=dict(type=target.get('receiverTypeName')or target.get('owner'),typeDefinitionIndex=target.get('receiverTypeIndex'))
                                if target.get('receiverTypeName')and '<'in target['receiverTypeName']:wanted=dict(wanted,genericDefinitionIndex=target.get('receiverTypeIndex'),genericArguments=target.get('receiverClassArguments'))
                                closed_receiver=reference_assignable(dict(type=v.type,genericDefinitionIndex=v.generic_definition,genericArguments=v.generic_arguments),wanted)
                                if closed_receiver:evidence.append(dict(instruction=ordinal,kind='closed-generic-receiver',metadataMethodIndex=target['metadataMethodIndex'],receiverDefinitionIndex=v.generic_definition,declaringTypeIndex=target.get('receiverTypeIndex'),receiverType=v.type))
                            erased_receiver=False
                            if value_receiver is not None:pass
                            elif not generic_receiver and not closed_receiver and v.identity!=target.get('receiverIdentity','owner') and not (receiver_compatible and v.source_type_index is not None and receiver_compatible(v.source_type_index,target.get('receiverTypeIndex'))):
                                # Only a proven dead entry argument on this
                                # exact owner can use our existing `this`.
                                # Operand-producing loads/calls already have
                                # ordered snapshots; keep their evaluation.
                                erased_receiver=can_use_current_receiver(target,v)
                                if not erased_receiver:raise ValueError('Object IR call receiver identity differs: '+describe(v)+(' ['+str(v.type)+' -> '+str(target.get('owner'))+']'))
                                evidence.append(dict(instruction=ordinal,kind='unused-instance-argument',metadataMethodIndex=target['metadataMethodIndex'],source=target['evidence'],discardedType=v.type,receiverTypeIndex=owner_index))
                            receiver=value_receiver if value_receiver is not None else 'this'if erased_receiver else '(('+wanted['type']+')'+v.text+')'if closed_receiver else v.text
                            if target.get('invoker'):
                                # Slot and interface operands were proven above; virtual dispatch is the source call.
                                for _ in range(2 if target['invoker']=='interface'else 1):stack.pop()
                            elif target.get('virtual') and not target.get('sealedDispatch'):
                                if v.text!='this' or target.get('receiverTypeIndex')==owner_index:raise ValueError('Object IR direct virtual call requires base or sealed proof')
                                receiver='base'
                        else:
                            if v.identity!='owner' or v.text!='this':raise ValueError('State IR instance call requires exact this receiver')
                            receiver='this'
                    text=receiver+'.@'+target['name']+'('+', '.join(cast(v,p)for v,p in zip(values,ps))+')'
                    if target.get('typeofCall'):
                        if values[0].identity!='type-handle':raise ValueError('Object IR GetTypeFromHandle argument is not a type token')
                        text=values[0].text
                    if target.get('operatorToken'):text='(('+target['parameters'][0]['type']+')('+cast(values[0],ps[0])+') '+target['operatorToken']+' ('+target['parameters'][1]['type']+')('+cast(values[1],ps[1])+'))'
                    if target.get('unaryOperatorToken'):text='('+target['unaryOperatorToken']+'(('+ps[0]['type']+')('+cast(values[0],ps[0])+')))'
                    if target.get('conversionOperator'):text='(('+target['result']['type']+')(('+ps[0]['type']+')('+cast(values[0],ps[0])+')))'
                    if target.get('propertyKind'):
                        indices=target.get('propertyIndexParameters',0)
                        accessor=receiver+'['+', '.join(cast(v,p)for v,p in zip(values[:indices],ps[:indices]))+']'if indices else receiver+'.@'+target['propertyName']
                        text=accessor if target['propertyKind']=='get'else accessor+' = '+cast(values[-1],ps[-1])
                    if target_api:
                        adapted=target_api(target,receiver,[cast(v,p)for v,p in zip(values,ps)])
                        if adapted:
                            text=adapted.pop('expression');evidence.append(dict(instruction=ordinal,kind='target-api-call',**adapted))
                    dependencies.add(target['metadataMethodIndex']);evidence.append(dict(instruction=ordinal,kind='call',metadataMethodIndex=target['metadataMethodIndex'],source=target['evidence'],**({'methodInfoArgument':method_info_note}if method_info_note else {})))
                    ret=target['result']
                    if object_abi and ret.get('components'):
                        address=stack.pop()
                        if address.identity not in ('frame','returnptr'):raise ValueError('Object IR struct return destination lacks writable scratch proof')
                        temp='greaCallResult'+str(ordinal);out.append('var '+temp+' = '+text+';')
                        for at,component in sorted(ret['components'].items()):
                            out.extend(write_component(address,at,component,temp+'.@'+component['target']))
                    elif adapter and adapter['resultDropped']:out.append('_ = '+text+';')
                    elif ret['identity']=='void':out.append(text+';')
                    else:
                        temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+text+';')
                        if object_abi and ret.get('scalarAbiField'):
                            f=ret['scalarAbiField'];stack.append(Value(temp+'.@'+f['target'],f['identity'],f['storage'],type=f['type']))
                            evidence.append(dict(instruction=ordinal,kind='scalar-value-call-result',type=ret['type'],fieldIndex=f.get('metadataFieldIndex')))
                        else:stack.append(Value(temp,ret['identity'],ret['storage'],type=ret.get('type'),source_type_index=ret.get('typeDefinitionIndex'),generic_definition=ret.get('genericDefinitionIndex'),generic_arguments=ret.get('genericArguments'),delegate=ret.get('delegateContract'),reference_key=('result',ordinal)))
                elif op==0x41:stack.append(Value(str(args[0]),'i32','i32',constant=args[0]))
                elif op==0x42 and object_abi:stack.append(Value(str(args[0]&0xffffffffffffffff)+'UL','i64','i64',constant=args[0]&0xffffffffffffffff))
                elif op==0x43:stack.append(Value('System.BitConverter.Int32BitsToSingle(unchecked((int)0x%08Xu))'%args[0],'float','float'))
                elif op in (0x28,0x2a,0x2c,0x2d,0x2e,0x2f) or op==0x2b and object_abi:
                    base=stack.pop()
                    if object_abi and op==0x28 and args[0]==2 and (base.rgctx or base.identity=='method-info' and base.method_usage and args[1]==16):
                        # Inlined shared generic code: method->klass->rgctx_data[k] (and its method pointer).
                        stage,usage,at=base.rgctx or ('method',base.method_usage,0)
                        step={('method',16):'klass',('klass',96):'data'}.get((stage,args[1]))
                        if step:stack.append(Value('greaRgctx','rgctx','metadata',rgctx=(step,usage,0)));continue
                        if stage=='data':stack.append(Value('greaRgctx','rgctx','metadata',rgctx=('entry',usage,at+args[1])));continue
                        if stage=='entry' and args[1]==4:stack.append(Value('greaRgctx','rgctx','metadata',rgctx=('pointer',usage,at)));continue
                        raise ValueError('Object IR RGCTX access shape is unproved')
                    if object_abi and base.delegate and op==0x28 and args[0]==2 and args[1]in (12,20,32):
                        out.append('if (object.ReferenceEquals('+base.text+', null)) throw new System.NullReferenceException();')
                        stack.append(Value('sourceDelegateDispatch','delegate-dispatch','metadata',dispatch=dict(receiver=base,offset=args[1])));continue
                    if base.storage=='i32' and base.constant is not None and op==0x28 and args==[2,0] and resolve_usage is not None:
                        usage=resolve_usage(base.constant)
                        if object_abi and usage['kind']=='type-info':
                            ti=usage['type'].get('typeDefinitionIndex')
                            if ti is None and primitive_types:ti=primitive_types.get(usage['type'].get('name'))
                            layout=static_fields(ti)if callable(static_fields)else static_fields.get(ti)
                            definition=(usage['type'].get('definition')or{}).get('typeDefinitionIndex')
                            if layout is None and ti is None and generic_static_type and definition is not None and usage['type'].get('arguments'):
                                layout=generic_static_type(definition,usage['type']['arguments'])
                                if layout:
                                    stack.append(Value(layout['type'],'type-info','metadata',layout['fields'],root=-2,type=layout['type'],generic_definition=definition,generic_arguments=usage['type']['arguments']));continue
                            if layout is None:
                                name=csharp_type(usage['type'].get('name',''))
                                if name is None:raise ValueError('Object IR static type layout unavailable')
                                stack.append(Value(name,'type-info','metadata',None,root=-2,type=name,source_type_index=ti,generic_definition=(usage['type'].get('definition')or{}).get('typeDefinitionIndex'),generic_arguments=usage['type'].get('arguments')));continue
                            stack.append(Value(layout['type'],'type-info','metadata',layout['fields'],root=-2,source_type_index=ti,type=layout['type']));continue
                        if object_abi and usage['kind']=='string-literal':
                            import json
                            stack.append(Value(json.dumps(usage['text'],ensure_ascii=True),'string','reference',type='string'));continue
                        if object_abi and usage['kind']=='il2cpp-type':
                            # ldtoken T: only Type.GetTypeFromHandle consumes it (C# `typeof(T)`).
                            name=csharp_type(usage['type'].get('name',''))
                            if name is None:raise ValueError('Object IR type token is not representable')
                            stack.append(Value('typeof('+name+')','type-handle','type-handle',type=name));continue
                        if usage['kind']not in ('method-definition','generic-method'):raise ValueError('State IR metadata load is not a bound method: '+str(usage['kind']))
                        stack.append(Value('sourceMethodInfo','method-info','metadata',constant=usage['metadataMethodIndex'],method_usage=usage if usage['kind']=='generic-method'else None));continue
                    if object_abi and base.identity=='type-info' and op==0x28 and args==[2,92]:
                        stack.append(replace(base,identity='static-fields',storage='pointer',writable_receiver=True));continue
                    try:f,root,text=field(base,args[1],op,args[0])
                    except ValueError:
                        inlined=inlined_call(base,row,node_index,nodes)if object_abi else None
                        if inlined:
                            target,width=inlined;skip_at[node_index+1]=width-1
                            text=base.text+'.@'+(target['propertyName']if target.get('propertyKind')=='get'else target['name']+'()')
                            dependencies.add(target['metadataMethodIndex']);evidence.append(dict(instruction=ordinal,kind='inlined-method',metadataMethodIndex=target['metadataMethodIndex'],instructions=width,source=target['evidence']))
                            ret=target['result']
                            if ret['identity']=='void':out.append(text+';')
                            else:
                                temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+text+';')
                                stack.append(Value(temp,ret['identity'],ret['storage'],type=ret.get('type'),source_type_index=ret.get('typeDefinitionIndex'),generic_definition=ret.get('genericDefinitionIndex'),generic_arguments=ret.get('genericArguments'),reference_key=ordinal))
                            continue
                        if not object_abi or op!=0x28 or args[0]!=2:raise
                        text=read_bits(base,args[1]);temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = unchecked((int)('+text+'));');stack.append(Value(temp,'i32','i32'));continue
                    temp='greaStateValue'+str(ordinal)
                    # Materialize reads at their source position. Delaying a read
                    # past a later store changes alias and null-exception behavior.
                    out.append('var '+temp+' = '+text+';');stack.append(Value(temp,f['identity'],f['storage'],f.get('members'),root,writable_receiver=base.writable_receiver,type=f.get('type'),delegate=f.get('delegateContract'),reference_key=ordinal,source_type_index=f.get('typeDefinitionIndex'),generic_definition=f.get('genericDefinitionIndex'),generic_arguments=f.get('genericArguments')))
                elif op in (0x36,0x38,0x3a,0x3b) or op==0x39 and object_abi:
                    v=stack.pop();base=stack.pop()
                    if not writable(base):raise ValueError('State IR foreign receiver mutation requires a separate contract')
                    if object_abi and base.identity=='frame':pending_frame_store=slot_type(v)
                    try:f,root,text=field(base,args[1],op,args[0],True)
                    except ValueError:
                        pending_frame_store=None
                        if not object_abi or op!=0x36 or args[0]!=2:raise
                        out.append(store_bits(base,args[1],integer(v)));continue
                    pending_frame_store=None
                    out.append(text+' = '+cast(v,f)+';');evidence.append(dict(instruction=ordinal,kind='store',rootFieldOffset=root,fieldOffset=args[1],targetType=f['type']))
                elif op==0x29 and object_abi:
                    if args[0]not in (2,3):raise ValueError('Object IR i64 load alignment is unproved')
                    base=stack.pop()
                    try:
                        f,root,text=field(base,args[1],op,args[0])
                        if f['storage']not in ('long','ulong'):raise ValueError('Not an integral i64 field')
                    except ValueError:pass
                    else:
                        temp='greaStateValue'+str(ordinal);out.append('var '+temp+' = '+text+';');stack.append(Value(temp,f['identity'],f['storage'],type=f['type'],source_type_index=f.get('typeDefinitionIndex'),generic_definition=f.get('genericDefinitionIndex'),generic_arguments=f.get('genericArguments')));continue
                    lo=read_bits(base,args[1]);hi=read_bits(base,args[1]+4);temp='greaPacked'+str(ordinal)
                    out.append('ulong '+temp+' = (ulong)('+lo+') | ((ulong)('+hi+') << 32);');stack.append(Value(temp,'i64','i64'))
                    evidence.append(dict(instruction=ordinal,kind='packed-load64',offset=args[1]))
                elif op in (0x37,0x3e) and object_abi:
                    if args[0]not in (2,3):raise ValueError('Object IR i64 store alignment is unproved')
                    value=stack.pop();base=stack.pop()
                    if value.storage not in ('i64','long','ulong'):raise ValueError('Object IR packed store needs an i64 value')
                    if op==0x37:
                        try:
                            f,_,dest=field(base,args[1],op,args[0],True)
                            if f['storage']not in ('long','ulong'):raise ValueError('Not an integral i64 field')
                        except ValueError:pass
                        else:
                            if not writable(base):raise ValueError('State IR foreign receiver mutation requires a separate contract')
                            out.append(dest+' = '+cast(value,f)+';');continue
                    value=replace(value,text=wide(value))
                    if op==0x3e and args[0]!=2:raise ValueError('Object IR i64.store32 alignment is unproved')
                    out.append(store_bits(base,args[1],value.text))
                    if op==0x37:out.append(store_bits(base,args[1]+4,'('+value.text+' >> 32)'))
                    evidence.append(dict(instruction=ordinal,kind='packed-store64'if op==0x37 else'packed-store32',offset=args[1]))
                elif op==0xa7 and object_abi:
                    value=stack.pop()
                    if value.storage not in ('i64','long','ulong'):raise ValueError('Object IR wrap needs i64')
                    bits=None if value.constant is None else value.constant&0xffffffff
                    constant=bits if bits is None or bits<0x80000000 else bits-0x100000000
                    stack.append(Value('unchecked((int)('+value.text+'))','i32','i32',constant=constant))
                elif op in (0xac,0xad) and object_abi:
                    value=integer(stack.pop());cast_type='long'if op==0xac else'uint'
                    stack.append(Value('unchecked((ulong)('+cast_type+')('+value+'))','i64','i64'))
                elif op in (0x30,0x31,0x32,0x33) and object_abi:
                    # i64.load8/16 (s/u): an exact narrow field widened as IL does.
                    base=stack.pop();f,_,text=field(base,args[1],{0x30:0x2c,0x31:0x2d,0x32:0x2e,0x33:0x2f}[op],args[0])
                    temp='greaStateValue'+str(ordinal);out.append('ulong '+temp+' = unchecked((ulong)(long)('+text+'));');stack.append(Value(temp,'i64','i64'))
                elif op in (0x3c,0x3d) and object_abi:
                    value=stack.pop();base=stack.pop()
                    if not writable(base):raise ValueError('State IR foreign receiver mutation requires a separate contract')
                    f,_,dest=field(base,args[1],{0x3c:0x3a,0x3d:0x3b}[op],args[0],True)
                    out.append(dest+' = unchecked(('+f['type']+')('+wide(value)+'));')
                elif op in (0x34,0x35) and object_abi:
                    base=stack.pop();f,_,text=field(base,args[1],0x28,args[0])
                    if f['storage']not in ('int','uint'):raise ValueError('Extended load requires exact i32 field')
                    temp='greaStateValue'+str(ordinal);value='unchecked((int)('+text+'))'if op==0x34 else'unchecked((uint)('+text+'))'
                    out.append('ulong '+temp+' = unchecked((ulong)('+('long'if op==0x34 else'uint')+')('+value+'));');stack.append(Value(temp,'i64','i64'))
                elif 0x50<=op<=0x5a and object_abi:
                    if op==0x50:stack.append(Value('('+wide(stack.pop())+' == 0UL)','bool','bool'));continue
                    b=wide(stack.pop());a=wide(stack.pop())
                    if op in (0x53,0x55,0x57,0x59):a='unchecked((long)('+a+'))';b='unchecked((long)('+b+'))'
                    operator={0x51:'==',0x52:'!=',0x53:'<',0x54:'<',0x55:'>',0x56:'>',0x57:'<=',0x58:'<=',0x59:'>=',0x5a:'>='}[op]
                    stack.append(Value('('+a+' '+operator+' '+b+')','bool','bool'))
                elif op in (0x7c,0x7d,0x7e,0x83,0x84,0x85,0x86,0x87,0x88) and object_abi:
                    count=stack.pop();value=stack.pop();a=wide(value);b=wide(count)
                    operator={0x7c:'+',0x7d:'-',0x7e:'*',0x83:'&',0x84:'|',0x85:'^',0x86:'<<',0x87:'>>',0x88:'>>'}[op]
                    if op in (0x86,0x87,0x88):b='unchecked((int)('+b+') & 63)'
                    if op==0x87:a='unchecked((long)('+a+'))'
                    constant=None
                    if value.constant is not None and count.constant is not None:
                        x,y,mask=value.constant&0xffffffffffffffff,count.constant&0xffffffffffffffff,0xffffffffffffffff
                        signed=x-(1<<64)if x>>63 else x
                        constant={0x7c:x+y,0x7d:x-y,0x7e:x*y,0x83:x&y,0x84:x|y,0x85:x^y,0x86:x<<(y&63),0x87:signed>>(y&63),0x88:x>>(y&63)}[op]&mask
                    stack.append(Value('unchecked((ulong)('+a+' '+operator+' '+b+'))','i64','i64',constant=constant))
                elif op==0x45:stack.append(Value('!('+truth(stack.pop())+')','bool','bool'))
                elif op in (0x46,0x47,0x48,0x49,0x4a,0x4b,0x4c,0x4d,0x4e,0x4f):
                    b=stack.pop();a=stack.pop();operators={0x46:'==',0x47:'!=',0x48:'<',0x49:'<',0x4a:'>',0x4b:'>',0x4c:'<=',0x4d:'<=',0x4e:'>=',0x4f:'>='}
                    if a.storage=='reference'or b.storage=='reference':
                        if op not in (0x46,0x47):raise ValueError('State IR reference ordering is invalid')
                        if a.storage!='reference':a,b=b,a
                        if b.storage=='i32'and b.constant==0:bt='null'
                        elif b.identity==a.identity:bt=b.text
                        else:raise ValueError('State IR reference comparison identities differ')
                        text=('!'if op==0x47 else'')+'object.ReferenceEquals('+a.text+', '+bt+')'
                    else:
                        at,bt=integer(a),integer(b)
                        if op in (0x49,0x4b,0x4d,0x4f):at='unchecked((uint)('+at+'))';bt='unchecked((uint)('+bt+'))'
                        text='('+at+' '+operators[op]+' '+bt+')'
                    stack.append(Value(text,'bool','bool'))
                elif op in (0x6a,0x6b,0x6c,0x71,0x72,0x73,0x74,0x75,0x76):
                    b=stack.pop();a=stack.pop()
                    if object_abi and a.rgctx and a.rgctx[0]=='data' and op in (0x6a,0x6b) and b.constant is not None:
                        stage,usage,at=a.rgctx;stack.append(replace(a,rgctx=(stage,usage,at+(b.constant if op==0x6a else -b.constant))));continue
                    if object_abi and op==0x6a and a.identity=='frame' and b.constant is not None:
                        offset=(a.constant or 0)+b.constant
                        if not 0<=offset<frame['size'] or offset%4:raise ValueError('Object IR scratch address outside frame')
                        stack.append(replace(a,constant=offset));continue
                    if object_abi and op==0x6a and a.constant is not None and (is_sequence(b)or b.element is not None):a,b=b,a
                    if object_abi and op in (0x6a,0x6b) and a.element is not None and b.constant is not None:
                        # LLVM may add the data header after the scaled index.
                        # Keep a symbolic address; only the eventual typed load,
                        # store or by-ref use can validate its complete offset.
                        offset=(a.interior or 0)+(b.constant if op==0x6a else -b.constant)
                        if not 0<=offset<4096:raise ValueError('Object IR array element displacement outside bounded address')
                        stack.append(replace(a,interior=offset))
                        evidence.append(dict(instruction=ordinal,kind='array-element-displacement',type=a.type,offset=offset));continue
                    if object_abi and op==0x6a and (is_sequence(a) or is_sequence(b)):
                        array,index=(a,b)if is_sequence(a)else(b,a)
                        if index.constant is None and index.interior is None and index.element is None and index.storage in integral:
                            text,factor=index.scaled or (integer(index),1)
                            stack.append(Value(array.text,'element','pointer',writable_receiver=True,type=array.type,interior=array.interior,element=dict(array=replace(array,interior=None),index=text,factor=factor)))
                            evidence.append(dict(instruction=ordinal,kind='array-element-address',type=array.type,factor=factor,baseOffset=array.interior or 0));continue
                    if object_abi and op in (0x6a,0x6b) and b.constant is not None and a.allocation is None and (a.interior is not None or a.storage=='reference' or a.identity=='static-fields'):
                        # IL2CPP takes a field address for its (inlined, no-op) write
                        # barrier; LLVM folds the field offset into the base pointer.
                        offset=(a.interior or 0)+(b.constant if op==0x6a else -b.constant)
                        if not 0<=offset<4096:raise ValueError('Object IR interior field address outside object')
                        stack.append(replace(a,interior=offset,storage='pointer' if a.storage=='reference' else a.storage,reference_key=None,delegate=None,dispatch=None,writable_receiver=a.writable_receiver or a.storage=='reference'));evidence.append(dict(instruction=ordinal,kind='field-address',offset=offset));continue
                    operator={0x6a:'+',0x6b:'-',0x6c:'*',0x71:'&',0x72:'|',0x73:'^',0x74:'<<',0x75:'>>',0x76:'>>'}[op]
                    at=integer(a)
                    if op==0x76:at='unchecked((uint)('+at+'))'
                    scaled=None
                    if object_abi and b.constant is not None and (op==0x74 and 0<=b.constant<4 or op==0x6c and b.constant in (1,2,4,8)):scaled=(at,1<<b.constant if op==0x74 else b.constant)
                    stack.append(Value('unchecked((int)('+at+' '+operator+' '+integer(b)+'))','i32','i32',scaled=scaled))
                elif op in (0x5b,0x5c,0x5d,0x5e,0x5f,0x60,0x92,0x93,0x94,0x95):
                    b=stack.pop();a=stack.pop()
                    if a.storage!='float' or b.storage!='float':raise ValueError('State IR f32 operands differ')
                    operator={0x5b:'==',0x5c:'!=',0x5d:'<',0x5e:'>',0x5f:'<=',0x60:'>=',0x92:'+',0x93:'-',0x94:'*',0x95:'/'}[op]
                    storage='bool' if op<0x61 else 'float';temp='greaStateValue'+str(ordinal)
                    text='('+a.text+' '+operator+' '+b.text+')'
                    if storage=='float':
                        support.add('wasm-float32');text='Grea.Recovery.Numerics.GreaWasmFloat32.'+{0x92:'Add',0x93:'Subtract',0x94:'Multiply',0x95:'Divide'}[op]+'('+a.text+', '+b.text+')'
                    out.append('var '+temp+' = '+text+';');stack.append(Value(temp,storage,storage))
                elif op in (0xb2,0xb3):
                    v=integer(stack.pop())
                    if op==0xb3:v='unchecked((uint)('+v+'))'
                    support.add('wasm-float32');stack.append(Value('Grea.Recovery.Numerics.GreaWasmFloat32.Round((float)('+v+'))','float','float'))
                elif op in (0x8b,0x8c,0x91):
                    v=stack.pop()
                    if v.storage!='float':raise ValueError('State IR f32 neg operand differs')
                    text='(-'+v.text+')' if op==0x8c else 'System.MathF.Sqrt('+v.text+')'if op==0x91 else 'System.BitConverter.Int32BitsToSingle(System.BitConverter.SingleToInt32Bits('+v.text+') & 0x7fffffff)'
                    stack.append(Value(text,'float','float'))
                elif op==0x100 and object_abi:
                    value=integer(stack.pop());temp='greaDispatchState'+str(ordinal);out.append('int '+temp+' = '+value+';')
                    branches=[]
                    for index,case in reversed(list(enumerate(args[0]))):branches=[(0x101,temp+' == '+str(index)),(0x04,case,branches)]
                    lines,returned=seq(branches,stack,reads(nodes[node_index+1:])|set(live_after));out.extend(lines)
                    evidence.append(dict(instruction=ordinal,kind='state-dispatch',cases=len(args[0])))
                elif op==0x101 and object_abi:stack.append(Value(args[0],'bool','bool'))
                elif general and op in (0x02,0x03):
                    if stack:raise ValueError('Object IR block entry carries operand values')
                    name=('greaBlock'if op==0x02 else'greaLoop')+str(ordinal);labels.append((op,name))
                    inner,inner_returned=seq(args[0],[],live_after|reads(nodes[node_index+1:]));labels.pop()
                    if op==0x03:out.append(name+'_start: ;')
                    out.append('{\n'+'\n'.join(inner)+'\n}')
                    if op==0x02 and name in targets_hit:out.append(name+'_end: ;')
                    returned=inner_returned and not(op==0x02 and name in targets_hit);evidence.append(dict(instruction=ordinal,kind='block'if op==0x02 else'loop'))
                elif general and op in (0x0c,0x0d,0x0e):
                    if op==0x0d:condition=truth(stack.pop())
                    elif op==0x0e:selector=integer(stack.pop())
                    if stack:raise ValueError('Object IR branch carries operand values')
                    if op==0x0e:
                        cases=['case '+str(i)+': '+jump(d)for i,d in enumerate(args[0])]
                        out.append('switch ('+selector+') {\n'+'\n'.join(cases)+'\ndefault: '+jump(args[1])+'\n}');returned=True
                    elif op==0x0d:out.append('if ('+condition+') '+jump(args[0]))
                    else:out.append(jump(args[0]));returned=True
                    evidence.append(dict(instruction=ordinal,kind={0x0c:'jump',0x0d:'conditional-jump',0x0e:'jump-table'}[op]))
                elif op==0x04:
                    branch_ordinal=ordinal
                    condition=truth(stack.pop());live=reads(nodes[node_index+1:])|set(live_after)
                    if stack:raise ValueError('State IR branch carries unmodelled operand stack')
                    before_alias=dict(aliases);before_written=set(written_return);before_frame=set(frame_written)
                    if_name='greaIf'+str(branch_ordinal)
                    if general:labels.append((0x04,if_name))
                    ys=[];ns=[];yes,yr=seq(args[0],ys,live);ya=dict(aliases);yw=set(written_return);yf=set(frame_written)
                    aliases.clear();aliases.update(before_alias);written_return=set(before_written);frame_written=set(before_frame)
                    no,nr=seq(args[1],ns,live);na=dict(aliases);nw=set(written_return);nf=set(frame_written)
                    if general:
                        labels.pop()
                        if if_name in targets_hit:yr=nr=False
                    if object_abi:
                        if yr and not nr:yw=set(nw);yf=set(nf)
                        elif nr and not yr:nw=set(yw);nf=set(yf)
                        elif yr and nr:ya={};na={}
                        aliases.clear();aliases.update(before_alias)
                        for index in set(ya)|set(na):
                            if index not in live:
                                aliases.pop(index,None);continue
                            av,bv=ya.get(index),na.get(index)
                            if yr and not nr:av=bv
                            elif nr and not yr:bv=av
                            if av==bv and (not (yr or nr) or av==before_alias.get(index)):
                                if av is not None:aliases[index]=av
                                continue
                            if av is None or bv is None or av.identity!=bv.identity or av.members or bv.members:raise ValueError('Object IR branch local identity merge is unproved')
                            typename=av.type or {'i32':'int','i64':'ulong','float':'float','int':'int','uint':'uint','bool':'bool','string':'string'}.get(av.storage)
                            if not typename:raise ValueError('Object IR local merge lacks managed type')
                            temp='greaPhi'+str(branch_ordinal)+'_'+str(index);out.append(typename+' '+temp+';')
                            if not yr:yes.append(temp+' = '+av.text+';')
                            if not nr:no.append(temp+' = '+bv.text+';')
                            aliases[index]=replace(av,text=temp,constant=None)
                        written_return=yw&nw;frame_written=yf&nf
                    if ys or ns:raise ValueError('State IR void branch leaves operand values')
                    out.append('if ('+condition+') {\n'+'\n'.join(yes)+'\n}'+(' else {\n'+'\n'.join(no)+'\n}'if args[1] or no else''));returned=yr and nr;evidence.append(dict(instruction=ordinal,kind='branch'))
                    if general and if_name in targets_hit:out.append(if_name+'_end: ;')
                elif object_abi and (op==0x44 or op in NUMERIC_EXTRA):
                    stack.append(numeric_extra(op,args,stack))
                elif op==0x00 and object_abi:
                    out.append('throw new System.InvalidOperationException("Original source unreachable instruction");');stack.clear();returned=True
                elif op==0x0f:
                    for p in parameter_locations.values():p.require_written(frame_written)
                    if hidden:
                        if stack or set(result['components'])!=written_return:raise ValueError('Object IR incomplete hidden return')
                        out.append('return greaResult;')
                    elif result['identity']=='void':
                        if stack:raise ValueError('State IR void return leaves values')
                        out.append('return;')
                    else:
                        if len(stack)!=1:raise ValueError('State IR return stack differs')
                        out.append('return '+cast(stack.pop(),result)+';')
                    returned=True
                else:raise ValueError('State IR unsupported instruction '+hex(op))
                if op in (0x20,0x22) and object_abi and inline_bodies and stack and stack[-1].storage=='reference' and stack[-1].source_type_index is not None:
                    # At a read of the receiver local, or at the tee that first stores it (the callee's
                    # initial `this` read is then the tee itself).
                    hit=inline_at(stack[-1],row[1],node_index,nodes,op==0x22)
                    if hit:
                        target,width=hit;receiver=stack.pop();skip_at[node_index+1]=width-1
                        args=[cast(v,q)for v,q in zip(target.get('arguments',[]),target.get('parameters',[]))]
                        if target.get('propertyKind')=='get':text=receiver.text+'.@'+target['propertyName']
                        elif target.get('propertyKind')=='set':text=receiver.text+'.@'+target['propertyName']+' = '+args[0]
                        else:text=receiver.text+'.@'+target['name']+'('+', '.join(args)+')'
                        dependencies.add(target['metadataMethodIndex']);evidence.append(dict(instruction=ordinal,kind='inlined-method-body',metadataMethodIndex=target['metadataMethodIndex'],instructions=width,source=target['evidence']))
                        ret=target['result']
                        if ret['identity']=='void':out.append(text+';')
                        else:
                            temp='greaStateValue'+str(ordinal)+'r';out.append('var '+temp+' = '+text+';')
                            call_result=Value(temp,ret['identity'],ret['storage'],type=ret.get('type'),source_type_index=ret.get('typeDefinitionIndex'),generic_definition=ret.get('genericDefinitionIndex'),generic_arguments=ret.get('genericArguments'),reference_key=ordinal)
                            if target.get('resultLocal')is None:stack.append(call_result)
                            else:bind_local_result(target['resultLocal'],nodes[node_index:node_index+width],call_result,out)
            except ValueError as error:
                if not diagnostic:raise
                # Diagnostics: record the root cause, apply the instruction's WASM stack effect
                # with opaque results, and continue. A failed constructor taints only
                # that allocation; later uses of it are cascades, even via local.get.
                effect=wasm_effect(op,args)
                pops=effect[0]if effect else 0
                operands=snapshot[len(snapshot)-pops:]if pops else[]
                causal=list(operands)
                if op==0x20 and general and id(row)in use_web:
                    w=use_web[id(row)]
                    causal.extend(v for v in [web_alias.get(w),*(definition_values.get((w,o))for o in webs[w]['reads'][id(row)])]if v is not None)
                root=not any(v.identity=='opaque'or v.storage=='pending'and v.text in failed_allocations for v in causal)
                failed_allocations.update(v.text for v in causal if v.storage=='pending')
                if root:blockers.append(dict(reason=str(error),instruction=ordinal))
                gap=len(gaps);gaps.append(dict(gap=gap,instruction=ordinal,root=root,reason=str(error)))
                if partial:
                    # Explicit, typed gap: execution of an unrecovered instruction always throws.
                    import json as gap_json
                    note=gap_json.dumps(('root: 'if root else'cascade: ')+str(error),ensure_ascii=True)
                    out.append(('throw new Grea.Recovery.GreaGapException('if op in (0x0c,0x0e,0x0f,0x00)else'Grea.Recovery.GreaGap.Unrecovered(')+str(gap)+', '+note+');')
                    support.add('grea-gap')
                stack[:]=snapshot[:len(snapshot)-pops]if pops<=len(snapshot)else[]
                if effect is None:returned=returned or op in (0x0c,0x0e,0x0f,0x00);continue
                stack.extend(Value('Grea.Recovery.GreaGap.'+{0x7f:'I32',0x7e:'I64',0x7d:'F32',0x7c:'F64'}.get(t,'I32')+'('+str(gap)+')'if partial else'greaGap','opaque',{0x7f:'i32',0x7e:'i64',0x7d:'float',0x7c:'double'}.get(t,'i32'))for t in effect[1])
                if op in (0x0c,0x0e,0x0f,0x00):returned=True
        return out,returned
    stack=[];lines,returned=seq(nodes,stack)
    if diagnostic and not partial:
        if set(pending_allocations)-failed_allocations:blockers.append(dict(reason='Object IR allocation never reaches its constructor',instruction=None))
        return dict(kind='diagnostic',blockers=blockers)
    def finish_gap(reason):
        # Partial bodies end in an explicit throwing gap instead of an invented result.
        gap=len(gaps);gaps.append(dict(gap=gap,instruction=None,root=not gaps,reason=reason))
        if not gaps[:-1]:blockers.append(dict(reason=reason,instruction=None))
        import json as gap_json
        lines.append('throw new Grea.Recovery.GreaGapException('+str(gap)+', '+gap_json.dumps(reason,ensure_ascii=True)+');');support.add('grea-gap')
    if pending_allocations:
        if not partial:raise ValueError('Object IR allocation never reaches its constructor')
        finish_gap('Object IR allocation never reaches its constructor');returned=True
    if not returned:
        try:
            for p in parameter_locations.values():p.require_written(frame_written)
            if hidden:
                if stack or set(result['components'])!=written_return:raise ValueError('Object IR incomplete hidden return')
                lines.append('return greaResult;')
            elif result['identity']=='void':
                if stack:raise ValueError('State IR void function leaves values')
            elif len(stack)==1:lines.append('return '+cast(stack.pop(),result)+';')
            else:raise ValueError('State IR function has no proved return')
        except ValueError as error:
            if not partial:raise
            finish_gap(str(error))
        stack.clear()if partial else None
    if stack and not partial:raise ValueError('State IR unconsumed operand values')
    if not lines and not field_initializers:raise ValueError('State IR does not classify no-op bodies')
    if moved_temps and any(re.search(r'\b'+t+r'\b',l)for l in lines for t in moved_temps):raise ValueError('Object IR constructor body uses a field initializer temporary')
    declarations=[('float ' if v.storage=='float' else 'double ' if v.storage=='double' else 'ulong ' if v.storage=='i64' else 'int ')+v.text+' = '+('0f' if v.storage=='float' else '0d' if v.storage=='double' else '0')+';' for v in local_slots.values()]
    declarations += [parameters[i-(0 if static else 1)]['type']+' '+v.text+' = @'+parameters[i-(0 if static else 1)]['name'].lstrip('@')+';'for i,v in sorted(param_slots.items())]
    declarations += ['float greaFrameWord'+str(at)+' = 0f;'for at in sorted(frame_used)]
    declarations += [d['type']+' greaSlot'+str(at)+' = default;'for at,d in sorted(frame_slots.items())]
    defaults={'float':'0f','bool':'false','reference':'null','string':'null'}
    declarations += [d['type']+' '+d['name']+' = '+(d.get('initial')or defaults.get(d['storage'],'default'))+';'for d in sorted(variables.values(),key=lambda d:d['name'])]
    declarations += [typename+' '+name+';'for name,typename in sorted(alias_declarations.items())]
    if hidden:declarations.insert(0,result['type']+' greaResult = default;')
    extra=dict(fieldInitializers=field_initializers,constructorBody='\n'.join(declarations+lines))if field_initializers else{}
    # Displayed source keeps the initializers (as the field-initializer recognizer does); owner rendering
    # places them on the field declarations and uses constructorBody for the body.
    shown=['this.@'+f['name']+' = '+f['expression']+';'for f in field_initializers]
    if partial:extra=dict(extra,partial=True,gaps=gaps,blockers=blockers)
    return dict(**extra,kind=('partial-object-ir'if partial else'typed-object-ir') if object_abi else 'typed-state-ir',source='\n'.join(shown+declarations+lines),fields=sorted(used),dependenciesNotClaimedRestored=sorted(dependencies),requiredRuntimeSupport=sorted(support),stateIR=dict(schemaVersion=1,operations=evidence,sourceInstructions=len(code),localTypes=list(local_types),metadataInitializers=initialized,scratchFrame=frame))
