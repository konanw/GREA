"""Prove metadata-only bodies and constructors with no effects beyond the base call.

A base call is retained as a C# initializer, not treated as an empty callee.
Static initialization, data reads, arithmetic, extra calls and writes are excluded.
"""
from grea.recovery.code.wasm.wasm_record_structures import instructions, tree
from grea.recovery.code.wasm.wasm_metadata_guards import rewrite
from grea.recovery.code.wasm.wasm_call_parameters import unused_entry_parameter


def recognize(body, signature, *, initializer, resolve_usage, constructor=False,
              base_candidates=(), resolve_call=None):
    if len(body)>512 or signature.get('results'):
        raise ValueError('No-extra-effects proof requires a bounded void body')
    code, local_types=instructions(body,state_constants=True,typed_locals=True,object_abi=True)
    count=len(code)
    if local_types:raise ValueError('No-extra-effects proof does not infer local initialization')
    initialized=[];code=rewrite(tree(code),initializer,resolve_usage,initialized)
    if code[-1:]==[(0x0f,)]:code=code[:-1]
    discarded=[];pos=0
    while pos+2<len(code) and code[pos][0]==0x41 and code[pos+1:pos+3]==[(0x28,2,0),(0x1a,)]:
        usage=resolve_usage(code[pos][1])
        if usage['kind']not in ('type-info','method-definition','generic-method'):
            raise ValueError('Discarded load is not an original type or method handle')
        discarded.append(dict(address=code[pos][1],usage=usage));pos+=3
    code=code[pos:];base=None
    if constructor:
        matches=[]
        for candidate in base_candidates:
            if candidate['signature']!=dict(params=[0x7f,0x7f],results=[]):continue
            original,locals_=instructions(candidate['body'],state_constants=True,typed_locals=True,object_abi=True)
            if not code:
                if locals_ or original not in ([(0x0b,)],[(0x0f,),(0x0b,)]):continue
                proof='original-empty-base-body'
            else:
                if len(code)<3 or code[0]!=(0x20,0):continue
                if len(code)==3 and code[2][0]==0x10:key=('direct',code[2][1],0)
                elif len(code)==4 and code[2][0]==0x41 and code[3][0]==0x11 and code[3][2]==0:key=('indirect',code[2][1],code[3][1])
                else:continue
                bound=resolve_call(key)if resolve_call else None
                if not bound or bound['source']!=candidate['source'] or bound['signature']!=candidate['signature']:continue
                argument=code[1]
                if argument!=(0x41,0):
                    if argument[0]!=0x20 or not 0<=argument[1]<len(signature['params']) or signature['params'][argument[1]]!=0x7f:continue
                if not unused_entry_parameter(candidate['body'],1):continue
                proof='original-base-call-with-unused-methodinfo'
            matches.append(dict(metadataMethodIndex=candidate['metadataMethodIndex'],owner=candidate['owner'],source=candidate['source'],proof=proof,initializer=' : base()',**({'classArguments':candidate['classArguments']}if candidate.get('classArguments')else{})))
        if not matches or (not code and len(matches)!=len(base_candidates)) or len({m['metadataMethodIndex']for m in matches})!=1:
            raise ValueError('No-extra-effects constructor lacks a unique original base proof')
        base=dict(matches[0],implementationProofs=matches)
    elif code:
        raise ValueError('Metadata-only void body has remaining instructions')
    proof=dict(kind='source-base-no-extra-effects'if constructor else'metadata-only-void',discardedHandles=discarded)
    if base:proof['baseConstructor']=base
    return dict(kind='source-base-constructor'if constructor else'source-noop',source='',fields=[],
                **(dict(baseConstructor=base,constructorBody='')if base else{}),
                dependenciesNotClaimedRestored=[base['metadataMethodIndex']]if base else[],
                stateIR=dict(schemaVersion=1,sourceInstructions=count,operations=[proof],metadataInitializers=initialized,scratchFrame=None,localTypes=[]))
