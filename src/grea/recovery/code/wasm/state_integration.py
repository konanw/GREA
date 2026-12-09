"""Merge proven state fragments into an existing owner candidate, never a project.

Token and owner boundaries are required; ambiguous declarations are refused.
Exact ordinary methods/properties and source-proven closed callback registrations
are changed; all other existing members retain their original text.
"""
import re
from grea.recovery.unity.unity_code_il import tokenize_csharp, _pairs, _scopes, _full_type_name


def integrate(text, owner, methods):
    tokens=tokenize_csharp(text);values=[t['value']for t in tokens]
    braces=_pairs(tokens,'{','}');namespaces,types=_scopes(tokens,braces)
    patches=[];properties={};generated=[]
    selected={m.get('metadataMethodIndex')for m in methods}
    for method in methods:
        if method.get('fieldInitializers'):raise ValueError('Pre-base field initializers require complete owner rendering')
        if method.get('kind')=='fluent-delegate-pair' and not set(method.get('dependenciesNotClaimedRestored',[]))<=selected:raise ValueError('Complete delegate registration integration requires both selected callback bodies')
    def locate(signature,qualified=None):
        variants={signature,re.sub(r'\b'+re.escape(owner.rsplit('.',1)[-1])+r'\.', '', signature)};found=set()
        if qualified:variants.add(qualified)
        for variant in variants:
            needle=[t['value']for t in tokenize_csharp(variant)]
            for start in range(len(values)-len(needle)):
                end=start;n=0;depth=0
                while n<len(needle)and end<len(values):
                    # Defaults affect callers, not this explicit-argument body.
                    # Preserve the existing declaration; only skip a bounded
                    # literal while locating the exact original parameter list.
                    if depth and values[end]=='='and end+2<len(values)and values[end+1]in ('null','true','false')and values[end+2]in (',',')'):
                        end+=2;continue
                    if values[end]!=needle[n]:break
                    depth+=(values[end]=='(')-(values[end]==')');end+=1;n+=1
                if n!=len(needle)or end>=len(values)or values[end]!='{' or end not in braces:continue
                enclosing=[t for t in types if t['open']<start<t['close']]
                if not enclosing:continue
                scope=min(enclosing,key=lambda t:t['close']-t['open'])
                if _full_type_name(scope,namespaces,types)==owner:found.add((start,end,braces[end]))
        if len(found)!=1:raise ValueError('State integration needs exactly one original declaration: '+signature)
        return next(iter(found))
    for method in methods:
        if method.get('native'):
            mapping=method['native'];binding=method.get('registrationBinding');index=method.get('metadataMethodIndex')
            if type(index)is not int or mapping!=dict(owner=owner,name='GreaSourceMethod'+str(index),isStatic=False) or not binding or not re.fullmatch(r'private void <[A-Za-z_]\w*>b__\d+_\d+\(\) \{ \}',method['signature']):raise ValueError('Explicit proven closed callback mapping required')
            name=mapping['name'];_,opening,end=locate(binding['signature'][:-4].strip());matches=[]
            if not re.fullmatch(r'recoveredBacking_[A-Za-z_]\w*',binding['field']) or binding['field']not in values:raise ValueError('Callback lacks original backing field')
            full=[m for m in methods if m.get('metadataMethodIndex')==binding.get('metadataMethodIndex') and m.get('kind')=='fluent-delegate-pair']
            replacement='this.@'+binding['field']+' = this.@'+name+';'
            if full:
                if len(full)!=1 or index not in full[0].get('dependenciesNotClaimedRestored',[]) or replacement not in full[0]['source']:raise ValueError('Full registration does not bind the exact recovered callback')
            else:
                prefix=['this','.',binding['property'],'=','(',')','=>','{']
                for at in range(opening+1,end):
                    if values[at:at+len(prefix)]==prefix:
                        op=at+len(prefix)-1;cl=braces.get(op)
                        if cl is not None and cl+1<end and values[cl+1]==';':matches.append((at,cl+1))
                bound=[t['value']for t in tokenize_csharp(replacement)]
                existing=[at for at in range(opening+1,end-len(bound)+1)if values[at:at+len(bound)]==bound]
                if len(matches)==1 and not existing:
                    at,cl=matches[0];patches.append((tokens[at]['start'],tokens[cl]['end'],replacement))
                elif len(existing)!=1 or matches:raise ValueError('Callback registration needs one original lambda or exact previous binding')
            if name in values:
                _,start,finish=locate('private void '+name+'()');patches.append((tokens[start]['end'],tokens[finish]['start'],'\n'+method['source']+'\n'))
            else:generated.append('private void '+name+'() {\n'+method['source']+'\n}')
            continue
        signature=method['signature'];prop=re.fullmatch(r'(.+?) (get|set)_(\w+)\((.*?)\) \{ \}',signature)
        if prop:
            properties.setdefault(prop[3],{})[prop[2]]=method;continue
        if not signature.endswith(' { }'):raise ValueError('Concrete source method required for integration')
        _,start,end=locate(signature[:-4].strip(),method.get('qualifiedSignature',signature)[:-4].strip())
        patches.append((tokens[start]['end'],tokens[end]['start'],'\n'+method['source']+'\n'))
    for name,accessors in properties.items():
        get=accessors.get('get');setter=accessors.get('set')
        if not get:raise ValueError('Property integration requires original getter type')
        head=get['signature'].split(' get_',1)[0]
        start,opening,end=locate(head+' '+name)
        if values[opening+1:end]!=['get',';','set',';']:
            for kind,method in accessors.items():
                candidates=[i for i in range(opening+1,end-1)if values[i]==kind and values[i+1]=='{'and i+1 in braces]
                if len(candidates)!=1:raise ValueError('Exact original property accessor body required')
                op=candidates[0]+1;cl=braces[op]
                patches.append((tokens[op]['end'],tokens[cl]['start'],'\n'+method['source']+'\n'))
            continue
        if not setter:raise ValueError('Complete paired property source bodies required')
        fields=get['fieldBindings']
        if len(fields)!=1 or get['fields']!=setter['fields']or fields[0]['sourceName']!='<'+name+'>k__BackingField':raise ValueError('Property backing field identity differs')
        field=fields[0];replacement='private '+field['type']+' '+field['target']+'; '+head+' '+name+' { get { '+get['source']+' } set { '+setter['source']+' } }'
        patches.append((tokens[start]['start'],tokens[end]['end'],replacement))
    if generated:
        scopes=[t for t in types if _full_type_name(t,namespaces,types)==owner]
        if len(scopes)!=1:raise ValueError('Unique original callback host required')
        at=tokens[scopes[0]['close']]['start'];patches.append((at,at,'\n'+'\n'.join(generated)+'\n'))
    ordered=sorted(patches)
    if any(a[1]>b[0]for a,b in zip(ordered,ordered[1:])):raise ValueError('Overlapping state integration spans')
    for start,end,value in reversed(ordered):text=text[:start]+value+text[end:]
    return text
