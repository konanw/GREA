"""Recover a class-context call through a property with directly forwarded ref/out arguments."""
from collections import defaultdict
import re

from .wasm_generic_facts import arguments_key, closed, type_key
from .wasm_open_context import CONTEXT_CALL
from .wasm_record_structures import instructions
from .wasm_shared_constructors import bound_specializations
from .wasm_shared_events import effective_entries
from .source_signatures import split_arguments


def call_chain(code):
    if code[-2:]==[(0x0f,),(0x0b,)]:
        code=code[:-2]
    elif code[-1:]==[(0x0b,)]:
        code=code[:-1]
    if (len(code)<4 or code[0]!=(0x20,0) or code[1][0]!=CONTEXT_CALL or code[-1][0]!=CONTEXT_CALL or
            any(r[0]!=0x20 or len(r)!=2 or r[1]<1 for r in code[2:-1])):
        raise ValueError('Shared forwarding method has additional effects or an indirect argument')
    return code[1][1],code[-1][1],[r[1]-1 for r in code[2:-1]]


def recover(m,t,signature,param_names,*,resolver,param_types,variables,registrations,slots,functions,modules,data,types,
            imports,bindings,specifications,method_spec,sharing,variants,context,accessible,property_of,substitute,reference,make_context):
    md=resolver.metadata
    owner=t['index']
    index=m['index']
    def checked(condition,message):
        if not condition:
            raise ValueError(message)

    def described(td,declaring,arguments):
        if td['pinned']:
            raise ValueError('Pinned forwarding parameter')
        def template(v):
            if v['typeKind']==19:
                return v['genericContainerIndex']==md['types'][declaring]['genericContainerIndex'] and 0<=v['number']<len(arguments)
            if 'definition' in v:
                return v['definition']['typeKind']==18 and all(template(a) for a in v['arguments'])
            return closed(v)
        indirect=td['byRef']
        value=dict(td,byRef=False) if indirect else td
        checked(template(value),'Forwarded generic parameter belongs to a different declaration')
        direction=''
        if indirect:
            attr=resolver.image.word(td['address']+4)&3
            checked(attr in (0,2),'Unsupported forwarded input reference')
            direction='out' if attr==2 else 'ref'
        return substitute(value,(arguments,[])),direction

    def abi(td,direction,concrete):
        actual=substitute(td,(concrete,[]))
        checked(closed(actual),'Forwarding ABI requires an exactly closed argument')
        if direction:
            return 127
        if reference(actual):
            return 127
        kind=actual['typeKind']
        checked(kind in range(2,14),'Unsupported forwarded value ABI')
        return {10:126,11:126,12:125,13:124}.get(kind,127)

    args=param_types(m)
    ret=resolver.registered_type(m['returnTypeIndex'])
    checked(not ret['byRef'] and not ret['pinned'] and ret['typeKind']!=1,'Shared forwarded result is not a managed value')
    groups=defaultdict(list)
    closed_arguments={}
    for registration in registrations:
        spec=registration[0]
        definition,concrete,method_args=method_spec(spec)
        checked(definition==index and not method_args and len(concrete)==len(variables) and all(map(closed,concrete)),
                'Invalid class forwarding specialization')
        closed_arguments[spec]=concrete
        parameter_abi=tuple(abi(*described(td,owner,concrete),concrete) for td in args)
        groups[(parameter_abi,abi(*described(ret,owner,concrete),concrete))].append(registration)
    effective={}
    for (ps,result),group in groups.items():
        effective.update(effective_entries(group,slots,functions,modules,data,types,imports,bindings,abi=dict(params=[127,*ps,127],results=[result])))
    proofs=[]
    first=None
    for (spec,slot,sh,fn),shadowed in sorted(effective.items()):
        cb=modules[sh][fn]
        checked(cb['bytes']<=256,'Shared forwarding source exceeds straight-line budget')
        original=data[sh][cb['offset']:cb['offset']+cb['bytes']]
        code,locals_=instructions(original,state_constants=True,typed_locals=True,object_abi=True)
        checked(not locals_,'Shared forwarding method declares temporaries')
        concrete=closed_arguments[spec]
        def bind(at,actual):
            target_spec,evidence=context(owner,at,'method')
            target,class_args,method_args=method_spec(target_spec)
            cm=md['methods'][target]
            ti=cm['declaringType']
            checked(not method_args and cm['genericContainerIndex']<0 and not cm['flags']&0x2410 and
                    (not cm['flags']&0x40 or cm['flags']&0x20 or md['types'][ti]['flags']&0x100) and
                    accessible(cm['flags']&7,ti,owner) and re.fullmatch(r'[A-Za-z_]\w*',cm['name']),
                    'Unbound virtual, inaccessible or special forwarding target')
            ps=[described(td,ti,class_args) for td in param_types(cm)]
            rt,direction=described(resolver.registered_type(cm['returnTypeIndex']),ti,class_args)
            checked(not direction and rt['typeKind']!=1 and actual==dict(params=[127,*[abi(*v,concrete) for v in ps],127],
                    results=[abi(rt,'',concrete)]),'Call ABI differs from the class context')
            return dict(metadataMethodIndex=target,evidence=evidence,parameters=ps,returns=rt,owner=ti,arguments=class_args,name=cm['name'])
        opened=make_context(bind,types[sh],globals_=bindings[sh]['globals'])
        code=opened.rewrite(code,None,len(args)+1)
        getter,callee,order=call_chain(code)
        left,right=opened.calls[getter],opened.calls[callee]
        formals=left['arguments']
        checked(left['owner']==owner and not left['parameters'] and len(formals)==len(variables) and
                all(td['typeKind']==19 and td['number']==n and td['genericContainerIndex']==t['genericContainerIndex'] and
                    not td['byRef'] and not td['pinned'] for n,td in enumerate(formals)),
                'Getter does not act on the declaring instance')
        prop=property_of(md['methods'][left['metadataMethodIndex']],left['metadataMethodIndex'],[])
        receiver=left['returns']
        checked(prop and prop['propertyKind']=='get' and not prop['propertyIndexParameters'] and
                receiver.get('definition',{}).get('typeKind')==18 and receiver['definition']['typeDefinitionIndex']==right['owner'] and
                arguments_key(receiver['arguments'])==arguments_key(right['arguments']) and not md['methods'][right['metadataMethodIndex']]['flags']&0x800,
                'Second call is not on the returned generic property')
        declared=[described(td,owner,formals) for td in args]
        spelling=split_arguments(signature.split('(',1)[1].split(')',1)[0])
        checked([next((s for s in ('ref','out','in') if v.startswith(s+' ')),'') for v in spelling]==[d for _,d in declared],
                'Forwarded source parameter modifier differs from metadata')
        checked(all(n<len(args) for n in order) and [(type_key(declared[n][0]),declared[n][1]) for n in order]==
                [(type_key(td),direction) for td,direction in right['parameters']] and
                all(n in order for n,(_,direction) in enumerate(declared) if direction=='out') and
                type_key(described(ret,owner,formals)[0])==type_key(right['returns']),'Forwarded argument, assignment or return type differs')
        passed=[(declared[n][1]+' ' if declared[n][1] else '')+'@'+param_names[n].lstrip('@') for n in order]
        source='return this.@'+prop['propertyName']+'.@'+right['name']+'('+', '.join(passed)+');'
        shape=(source,prop['propertyToken'],left['metadataMethodIndex'],right['metadataMethodIndex'],order)
        checked(first is None or first==shape,'Specializations forward different methods or arguments')
        first=shape
        proofs.append(dict(methodSpecIndex=spec,slot=slot,segmentSha256=sh,functionIndex=fn,sha256=cb['sha256'],
                           shadowedForwarders=shadowed,context=opened.proof,abi=cb['typeSignature']))
    checked(proofs,'Missing class forwarding implementations')
    specializations=bound_specializations([n for n,_ in specifications],set(closed_arguments),method_spec,sharing,variants)
    source,token,getter,callee,order=first
    return dict(kind='shared-instance-reference-forwarding',source=source,metadataMethodIndex=index,typeIndex=owner,type=resolver.name(owner),
                token=m['token'],signature=signature,qualifiedSignature=signature,**{k:proofs[0][k] for k in ('slot','segmentSha256','functionIndex','sha256')},
                sharedImplementations=proofs,sharedInstance=dict(specializations=specializations,propertyToken=token,forwardedParameters=order),
                dependenciesNotClaimedRestored=sorted({getter,callee}),fieldBindings=[],
                parameterBindings=[dict(sourceName=n,nativeName=n) for n in param_names],fragment=f'fragments/{index}.cs.txt')
