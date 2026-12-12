"""Express a direct call with a dead instance argument inside its declaring type."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re

from .wasm_state_ir import csharp_type


def projection(target, member, parameters, result, lifted, assembly):
    if (lifted.get('partial') or lifted.get('fieldInitializers') or lifted.get('requiredReceiverBodies')
            or lifted.get('requiredLookupReaders')
            or re.search(r'\b(?:this|base)\b', lifted['source'])):
        return None
    types = [csharp_type(p['type']) for p in parameters]
    returns = csharp_type(result['type'])
    if not returns or not all(types):
        return None
    arguments = ', '.join(t+' @'+p['name'].lstrip('@') for t,p in zip(types,parameters))
    source = lifted['source']
    row = dict(metadataMethodIndex=target['metadataMethodIndex'], typeIndex=target['receiverTypeIndex'],
                owner=target['owner'], assembly=assembly.removesuffix('.dll'), member=member,
                signature=returns+' Invoke('+arguments+')', body=source,
                bodySha256=hashlib.sha256(source.encode()).hexdigest(),
                original={k:v for k,v in target['evidence'].items() if k in ('slot','token','functionIndex','sha256','segmentSha256')},
                dependencies=lifted['dependenciesNotClaimedRestored'], requiredRuntimeSupport=lifted['requiredRuntimeSupport'])
    if 'receiverBodyVisibility' in target:
        row['visibility']=target['receiverBodyVisibility']
    return row


def lookup_reader_forwarder(target, type_index, assembly):
    """A public entry emitted with an inaccessible original static table reader."""
    param=csharp_type(target['parameters'][0]['type'])
    if not param or not assembly:
        return None
    index=target['metadataMethodIndex']
    name='GreaLookupReader'+str(index)
    return dict(metadataMethodIndex=index, typeIndex=type_index, owner=target['owner'],
                assembly=assembly.removesuffix('.dll'), member=name, qualifiedName='Grea.Recovery.'+name,
                parameterType=param, sourceName=target['name'])


def collect(records, *, reviewed=None):
    """Keep proven projections referenced by the emitted body, including reviewed bodies."""
    from .wasm_instance_fields import accessor_key
    from grea.recovery.unity.unity_code_il import tokenize_csharp

    reviewed = reviewed or {}
    owners = {}
    for row in records:
        body = reviewed.get(row.get('metadataMethodIndex'))
        references = None if body is None else {token['value'].lstrip('@') for token in tokenize_csharp(body)}
        fragments = [row, *(a.get('partialBody', {}) for a in row.get('attempts') or ())]
        for fragment in fragments:
            for item in fragment.get('requiredReceiverBodies', ()):
                if references is not None and item['member'] not in references:
                    continue
                by_method = owners.setdefault(item['typeIndex'], {})
                index = item['metadataMethodIndex']
                if by_method.setdefault(index, item) != item:
                    raise ValueError('Different receiver-independent bodies for the same original method')
            for item in fragment.get('requiredFieldAccessors', ()):
                if references is not None and item['member'] not in references:
                    continue
                members=owners.setdefault(item['typeIndex'],{})
                key=accessor_key(item)
                if members.setdefault(key,item)!=item:
                    raise ValueError('Different declarations for the same original instance field')
            for item in fragment.get('requiredLookupReaders', ()):
                if references is not None and item['member'] not in references:
                    continue
                members=owners.setdefault(item['typeIndex'],{})
                key='lookup-reader',item['metadataMethodIndex']
                if members.setdefault(key,item)!=item:
                    raise ValueError('Different declarations for the same original table reader')
    return owners


def insert(text, qualified_name, bodies):
    from grea.recovery.unity.unity_code_il import tokenize_csharp, _pairs, _scopes, _full_type_name
    tokens = tokenize_csharp(text)
    braces = _pairs(tokens, '{', '}')
    spaces, types = _scopes(tokens, braces)
    owners = [t for t in types if _full_type_name(t, spaces, types)==qualified_name]
    if len(owners)!=1:
        raise ValueError('Receiver-independent call needs one original declaring type')
    at = tokens[owners[0]['close']]['start']
    members = []
    for index, item in sorted((k,v) for k,v in bodies.items() if isinstance(k,int)):
        member = 'GreaDirectCall'+str(index)
        visibility=item.get('visibility','internal')
        if (visibility not in ('internal','protected','private protected','private') or
                item['owner']!=qualified_name or item['member']!=member or
                hashlib.sha256(item['body'].encode()).hexdigest()!=item['bodySha256']):
            raise ValueError('Receiver-independent body identity differs')
        # A nested class can access original private state without initializing
        # its outer type ahead of the class-initializer operations in the body.
        declaration = ('    '+visibility+' static class '+member+' {\n        internal static '+item['signature']+
                       ' {\n'+item['body']+'\n        }\n    }\n')
        if declaration in text:
            continue
        if any(t['name']==member for t in types):
            raise ValueError('Receiver-independent declaration collides with a source type')
        members.append(declaration)
    from .wasm_instance_fields import accessor_key, declaration as field_declaration
    forwarders=[]
    for key,item in sorted((k,v) for k,v in bodies.items() if not isinstance(k,int)):
        if key[0]=='lookup-reader':
            name='GreaLookupReader'+str(key[1])
            if (item['owner']!=qualified_name or item['member']!=name or item['qualifiedName']!='Grea.Recovery.'+name
                    or not re.fullmatch(r'[A-Za-z_]\w*',item['sourceName']) or not csharp_type(item['parameterType'])):
                raise ValueError('Original table reader forwarding identity differs')
            parameter=item['parameterType']
            if parameter not in ('int','uint'):
                parameter='global::'+parameter
            argument='unchecked(('+parameter+')index)'
            call='global::'+qualified_name+'.@'+item['sourceName']+'('+argument+')'
            declaration=('\nnamespace Grea.Recovery { public static class '+name+' {\n'
                         '    public static int Read(int index) => unchecked((int)'+call+');\n'
                         '} }\n')
            if declaration not in text:
                if any(_full_type_name(t,spaces,types)==item['qualifiedName'] for t in types):
                    raise ValueError('Lookup reader forwarder collides with a source type')
                forwarders.append(declaration)
            continue
        if key!=accessor_key(item) or item['owner']!=qualified_name:
            raise ValueError('Different owner for original instance storage')
        members.append(field_declaration(text,tokens,braces,owners[0],item))
    text=text[:at]+''.join(members)+text[at:]
    if forwarders:
        file_namespace=next((tokens[scope['start']] for scope in spaces
                             if tokens[scope['start']]['value']==';'),None)
        if file_namespace:
            # The public bridge is in a companion namespace. Use a namespace
            # block for the existing file before adding its sibling.
            mark=file_namespace['start']
            text=text[:mark]+' {'+text[mark+1:]+'\n}\n'
        text+=''.join(forwarders)
    return text


def supplemental_owners(out,projections,native_owners,receiver_owners,source,md,run_batch,stored_batch,partition_families):
    supplemental={}
    absent=sorted(projections.keys()-native_owners.keys())
    if not absent:return supplemental
    if not set(absent)<=receiver_owners:raise ValueError('Receiver-independent method falls outside source assembly policy')
    children=defaultdict(list)
    for t in md['types']:
        if t['declaringIl2CppTypeIndex']>=0 and t['index'] in receiver_owners:
            children[t['declaringIl2CppTypeIndex']].append(t['index'])
    descendants=set(absent)
    pending=list(absent)
    while pending:
        t=md['types'][pending.pop()]
        for child in children[t['byvalTypeIndex']]:
            if child not in descendants:
                descendants.add(child)
                pending.append(child)
    groups,oversized=partition_families(md['types'],descendants)
    if oversized:raise ValueError('Receiver-independent declaration family exceeds the owner budget')
    for n,group in enumerate(groups,1):
        required=sorted(set(group)&projections.keys())
        folder=out/'receiver-dependencies'/str(n)
        folder.mkdir(parents=True,exist_ok=True)
        # Preserve each native target and its type initializer when its declaring type
        # was previously supplied by declaration closure. Neither enlarges the cohort.
        wanted={key if isinstance(key,int) else key[1] for ti in required for key in projections[ti]
                if isinstance(key,int) or key[0]=='lookup-reader'}
        for ti in required:
            owner=md['types'][ti]
            wanted.update(i for i in range(owner['methodStart'],owner['methodStart']+owner['methodCount']) if md['methods'][i]['name']=='.cctor')
        request=dict(source,bodyMethodIndices=sorted(wanted))
        for k in ('reviewedMethods','externalMethodSurfaces','compatibilitySources','dependencyClosure'):
            request.pop(k,None)
        receipt=stored_batch(folder)
        if receipt is None:
            run_batch(folder,request,group,frozenset())
            receipt=stored_batch(folder)
        if receipt['status']!='prepared':raise ValueError('Cannot render original receiver-independent dependency: '+str(receipt.get('error')))
        dependency_report=json.loads(Path(receipt['report']).read_bytes())
        support=requested_runtime_support(dependency_report,wanted)
        for o in dependency_report['owners']:
            ti=o['typeIndex']
            if ti in required and (not o.get('candidate') or o.get('memberFragment')):
                raise ValueError('Missing declaring type for a receiver-independent body')
            native_owners[ti]=dict(o,report=receipt['report'])
            if ti in required:
                supplemental[ti]=dict(methods=sorted(k if isinstance(k,int) else k[1] for k in projections[ti]
                                                      if isinstance(k,int) or k[0]=='lookup-reader'),
                                      reportSha256=hashlib.sha256(Path(receipt['report']).read_bytes()).hexdigest())
                fields=sorted({k[1] for k in projections[ti] if not isinstance(k,int) and k[0]!='lookup-reader'})
                if fields:
                    supplemental[ti]['fields']=fields
                if support:
                    supplemental[ti]['runtimeSupport']=support
    return supplemental


def requested_runtime_support(report,wanted):
    """Runtime support needed by the requested bodies of one dependency batch, full or partial."""
    required=set()
    for row in report.get('matchedMethods',()):
        if row['metadataMethodIndex'] in wanted:
            required.update(row.get('requiredRuntimeSupport',()))
    for row in report.get('blockedMethods',()):
        if row['metadataMethodIndex'] in wanted:
            for attempt in row.get('attempts') or ():
                required.update(attempt.get('partialBody',{}).get('requiredRuntimeSupport',()))
    return sorted(required)
