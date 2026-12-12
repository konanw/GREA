"""Source-checked owner declarations, including members without native slots.

These are candidate declarations, never proof of a method implementation.
"""
import re
import struct
from grea.recovery.code.wasm.generic_declarations import method_parameters, type_parameters
from grea.recovery.code.wasm.source_signatures import required_signature, split_arguments


def qualify_object_types(raw, metadata, owner, block, methods, resolve_type):
    """Disambiguate dump's Object spelling by each exact metadata type index.

    A file-wide UnityEngine.Object alias is unsafe when System.Object and engine
    objects occur in the same owner. Generic/array arguments require complete registered identities.
    """
    evidence=[]
    def name(index,member,spelling='Object'):
        full=resolve_type(index)
        if full=='object':full='System.Object'
        full=re.sub(r'`\d+', '',full)
        if not re.fullmatch(r'[A-Za-z_][\w.<> ,\[\]]*',full):raise ValueError('Object-containing registered type has unsupported syntax')
        def short(text):
            text=re.sub(r'\b(?:[A-Za-z_]\w*\.)+([A-Za-z_]\w*)',r'\1',text)
            return re.sub(r'\s+','',text).replace('object','Object')
        if short(full)!=short(spelling):raise ValueError('Object shorthand disagrees with registered type')
        evidence.append(dict(member=member,sourceTypeIndex=index,qualifiedType=full));return full
    for field in metadata['fields'][owner['fieldStart']:owner['fieldStart']+owner['fieldCount']]:
        pattern=r'(?m)^(\s*(?:public|private|protected|internal) (?:(?:readonly|static) )*)([^;\n]+)( '+re.escape(field['name'])+r'; // 0x[0-9a-fA-F]+)$'
        match=re.search(pattern,block)
        if match and re.search(r'\bObject\b',match[2]):block=re.sub(pattern,lambda m:m[1]+name(field['typeIndex'],field['name'],m[2])+m[3],block)
    ps,size=struct.unpack_from('<II',raw,8+10*8);rows=[]
    for row in methods:
        method=metadata['methods'][row['metadataMethodIndex']];signature=required_signature(row['signature']);head,sep,tail=signature.partition('(')
        result=re.fullmatch(r'((?:(?:public|private|protected|internal|static|virtual|override|abstract|sealed|new|extern) )*)(.+) ([^ ]+)',head)
        if result and re.search(r'\bObject\b',result[2]):head=result[1]+name(method['returnTypeIndex'],method['name']+' return',result[2])+' '+result[3]
        arguments,close,end=tail.partition(')');parts=split_arguments(arguments)
        for i,part in enumerate(parts):
            match=re.fullmatch(r'(.+?) (\w+(?: = .+)?)',part)
            if match and re.search(r'\bObject\b',match[1]):
                index=method['parameterStart']+i
                if index<0 or(index+1)*12>size:raise ValueError('Object parameter outside metadata')
                ti=struct.unpack_from('<i',raw,ps+index*12+8)[0];parts[i]=name(ti,method['name']+' parameter '+str(i),match[1])+' '+match[2]
        rows.append(dict(row,signature=head+sep+', '.join(parts)+close+end))
    return block,rows,evidence


def method_rows(metadata, owner, block):
    source = re.findall(r'// RVA: (?:0x[\dA-Fa-f]+|-1)[^\n]*\n\s*([^\n]+)', block)
    if len(source) != owner['methodCount']:
        raise ValueError('Original method declaration count differs')
    result = []
    for n, sig in enumerate(source):
        method = metadata['methods'][owner['methodStart']+n]
        match = re.fullmatch(r'(.+?) ([^\s(<]+(?:<[^<>]*>)?)\((.*)\)(?: \{ \}|;)', sig.strip())
        if not match:
            # Compiler-generated names are retained as evidence and rejected by
            # rendering, without preventing other owners in the batch.
            if method['name']+'(' not in sig:
                raise ValueError('Unsupported original method signature')
            result.append(dict(metadataMethodIndex=method['index'],signature=sig.strip(),abstract=bool(method['flags']&0x400)))
            continue
        name = match[2].split('<', 1)[0]
        if name != method['name'] or len(split_arguments(match[3])) != method['parameterCount']:
            raise ValueError('Original method name or parameter count differs')
        words = match[1].split()
        if ('static' in words) != bool(method['flags'] & 0x10) or ('abstract' in words) != bool(method['flags'] & 0x400):
            raise ValueError('Original method flags differ')
        result.append(dict(metadataMethodIndex=method['index'],signature=sig.strip(),abstract=bool(method['flags']&0x400)))
    return result


def property_contracts(raw, owner, methods, *, explicit_names=()):
    """Verify getter/setter ownership from v29, including write-only properties."""
    to,_=struct.unpack_from('<II',raw,8+19*8)
    start=struct.unpack_from('<i',raw,to+owner['index']*88+44)[0]
    count=struct.unpack_from('<H',raw,to+owner['index']*88+66)[0]
    po,ps=struct.unpack_from('<II',raw,8+4*8);so,ss=struct.unpack_from('<II',raw,8+2*8)
    if ps%20 or po+ps>len(raw) or so+ss>len(raw) or count and (start<0 or start+count>ps//20):
        raise ValueError('Property metadata outside source bounds')
    result={};used=set()
    for index in range(start,start+count):
        ni,getter,setter,attrs,token=struct.unpack_from('<IiiII',raw,po+index*20)
        if ni>=ss or token>>24!=0x17 or getter==setter or min(getter,setter)<-1:
            raise ValueError('Invalid property identity')
        end=raw.find(b'\0',so+ni,so+ss)
        if end<0:raise ValueError('Unterminated property name')
        name=raw[so+ni:end].decode('utf-8')
        if (not re.fullmatch(r'[A-Za-z_]\w*',name) and name not in explicit_names) or name in result:raise ValueError('Unsupported property name')
        accessors={}
        for kind,ordinal in [('get',getter),('set',setter)]:
            if ordinal==-1:continue
            if not 0<=ordinal<len(methods) or ordinal in used:raise ValueError('Property accessor outside owner or repeated')
            row=methods[ordinal]
            accessor=kind+'_'+name if name not in explicit_names else name.rsplit('.',1)[0]+'.'+kind+'_'+name.rsplit('.',1)[1]
            if not re.search(r'(?<![A-Za-z_])'+re.escape(accessor)+r'\(',row['signature']):raise ValueError('Property accessor source identity differs')
            used.add(ordinal);accessors[kind]=row['metadataMethodIndex']
        if not accessors:raise ValueError('Property has no source accessor')
        result[name]=dict(propertyIndex=index,token=f'0x{token:08x}',accessors=accessors)
    return result


def constraints(raw, declaration, *, method=False, resolve_type=None):
    parameters=(method_parameters if method else type_parameters)(raw,declaration)
    # Constraints with registered types remain explicit gaps until resolved.
    if any(p['flags']&3 or p['constraintTypeIndices'] and resolve_type is None for p in parameters):
        raise ValueError('Registered generic constraints or variance need separate lowering')
    clauses=[]
    for p in parameters:
        flags=p['flags'];items=[]
        if flags&4:items.append('class')
        if flags&8:items.append('struct')
        for i in p['constraintTypeIndices']:
            name=re.sub(r'`\d+','',resolve_type(i))
            if name=='System.ValueType'and flags&8:continue
            if not re.fullmatch(r'[A-Za-z_][\w.<> ,\[\]]*',name):raise ValueError('Unsupported registered generic constraint')
            items.append(name)
        if flags&16 and not flags&8:items.append('new()')
        if flags&4 and flags&8:raise ValueError('Conflicting generic source constraints')
        if items:clauses.append('where '+p['name']+' : '+', '.join(items))
    return parameters,' '.join(clauses)


def delegate_source(metadata, owner, header, methods, *, raw=None, resolve_type=None):
    parent=next((t for t in metadata['types']if t['byvalTypeIndex']==owner['parentTypeIndex']),None)
    if not parent or (parent['namespace'],parent['name'])!=('System','MulticastDelegate'):return None
    if owner['fieldCount'] or len(methods)!=2:
        raise ValueError('Unsupported delegate shape')
    ctor,invoke=methods
    if ctor['signature']!='public void .ctor(object object, IntPtr method) { }':raise ValueError('Delegate constructor identity differs')
    match=re.fullmatch(r'public virtual (.+) Invoke\((.*)\) \{ \}',invoke['signature'])
    decl=re.fullmatch(r'(public|internal|private|protected) sealed class ([A-Za-z_]\w*)(?:<([^<>]+)>)? : MulticastDelegate',header)
    if not match or not decl:raise ValueError('Delegate invocation identity differs')
    parameters=[];clauses=''
    if owner['genericContainerIndex']>=0:
        if raw is None:raise ValueError('Generic delegate requires source parameter metadata')
        parameters,clauses=constraints(raw,owner,resolve_type=resolve_type)
    if [p['name']for p in parameters] != ([n.strip()for n in decl[3].split(',')]if decl[3]else[]):raise ValueError('Generic delegate parameter identity differs')
    if raw is not None and resolve_type is not None:
        # A short name can bind to another type in the delegate's namespace.
        # Use the same registered identities as ordinary owner methods.
        _,_,qualified,_,gaps=qualify_named_types(raw,metadata,owner,'','',[invoke],resolve_type)
        if gaps:raise ValueError('Delegate signature has unresolved registered types')
        match=re.fullmatch(r'public virtual (.+) Invoke\((.*)\) \{ \}',qualified[0]['signature'])
        if not match:raise ValueError('Qualified delegate invocation identity differs')
    name=decl[2]+('<'+', '.join(p['name']for p in parameters)+'>'if parameters else'')
    return decl[1]+(' unsafe'if '*'in match[1]+match[2]else'')+' delegate '+match[1]+' '+name+'('+match[2]+')'+(' '+clauses if clauses else'')+';\n'


def enum_members(metadata, owner, name, block):
    underlying=re.search(r'^\s*public (sbyte|byte|short|ushort|int|uint|long|ulong) value__; // 0x0$',block,re.M)
    constants=re.findall(r'^\s*public const '+re.escape(name)+r' (\w+) = (-?\d+);$',block,re.M)
    fields=metadata['fields'][owner['fieldStart']:owner['fieldStart']+owner['fieldCount']]
    if not underlying or [f['name']for f in fields]!=['value__']+[n for n,_ in constants]or owner['methodCount']:
        raise ValueError('Incomplete enum layout or unsupported underlying type')
    ranges={'sbyte':(-128,128),'byte':(0,256),'short':(-2**15,2**15),'ushort':(0,2**16),'int':(-2**31,2**31),'uint':(0,2**32),'long':(-2**63,2**63),'ulong':(0,2**64)}
    low,high=ranges[underlying[1]]
    if any(not low<=int(v)<high for _,v in constants):
        raise ValueError('Enum value outside underlying type')
    return underlying[1],constants


def qualify_named_types(raw, metadata, owner, header, block, methods, resolve_type):
    """Bind every supported displayed type to its registered source identity.

    Missing generic data remains a named gap. Equal simple names in different
    assemblies/namespaces must not be resolved by a using-directive accident.
    """
    evidence=[];gaps=[]
    aliases={'Boolean':'bool','Byte':'byte','SByte':'sbyte','Int16':'short','UInt16':'ushort','Int32':'int','UInt32':'uint','Int64':'long','UInt64':'ulong','Single':'float','Double':'double','String':'string','Object':'object','Void':'void','Char':'char'}
    def short(value):
        value=re.sub(r'`\d+','',value).replace('global::','')
        value=re.sub(r'\b(?:[A-Za-z_]\w*\.)+([A-Za-z_]\w*)',r'\1',value)
        value=re.sub(r'\b[A-Za-z_]\w*\b',lambda m:aliases.get(m[0],m[0]),value)
        return re.sub(r'\s+','',value)
    def qualify(index,spelling,member):
        direction=re.match(r'(ref|out|in|params)\s+',spelling);prefix=direction[0]if direction else'';spelling=spelling[len(prefix):]
        try:
            full=re.sub(r'`\d+','',resolve_type(index))
            if short(full)!=short(spelling):raise ValueError('Display type differs from registered identity')
            if not re.fullmatch(r'[A-Za-z_]\w*(?:[\w.<> ,\[\]*]*)',full):raise ValueError('Registered declaration type has unsupported syntax')
        except ValueError as error:
            gaps.append(dict(member=member,sourceTypeIndex=index,reason=str(error)));return prefix+spelling
        evidence.append(dict(member=member,sourceTypeIndex=index,qualifiedType=full));return prefix+full
    for field in metadata['fields'][owner['fieldStart']:owner['fieldStart']+owner['fieldCount']]:
        pattern=r'(?m)^(\s*(?:public|private|protected|internal) (?:(?:readonly|static) )*)([^;\n]+)( '+re.escape(field['name'])+r'; // 0x[0-9a-fA-F]+)$'
        block=re.sub(pattern,lambda m:m[1]+qualify(field['typeIndex'],m[2],'field '+field['name'])+m[3],block)
    ps,size=struct.unpack_from('<II',raw,8+10*8);rows=[]
    for row in methods:
        m=metadata['methods'][row['metadataMethodIndex']];head,sep,tail=required_signature(row['signature']).partition('(');args,close,end=tail.partition(')')
        result=re.fullmatch(r'((?:(?:public|private|protected|internal|static|virtual|override|abstract|sealed|new|extern) )*)(.+) ([^ ]+)',head)
        if result:head=result[1]+qualify(m['returnTypeIndex'],result[2],'return '+str(m['index']))+' '+result[3]
        parts=split_arguments(args)
        # Blank metadata parameter names are legal; emit deterministic local names.
        for n,part in enumerate(parts):
            at=m['parameterStart']+n
            if at<0 or(at+1)*12>size:raise ValueError('Declaration parameter outside metadata')
            ti=struct.unpack_from('<i',raw,ps+at*12+8)[0]
            param=re.fullmatch(r'(.+?)\s+(@?\w+(?: = .+)?)',part)
            if param:parts[n]=qualify(ti,param[1],'parameter '+str(m['index'])+':'+str(n))+' '+param[2]
            else:
                full=qualify(ti,part,'parameter '+str(m['index'])+':'+str(n));parts[n]=full+' greaArg'+str(n)
        rows.append(dict(row,signature=head+sep+', '.join(parts)+close+end))
    if ' : 'in header and not re.search(r'\benum\b',header):
        start,parents=header.split(' : ',1);parts=split_arguments(parents);indices=[]
        if owner['parentTypeIndex']>=0:
            parent=resolve_type(owner['parentTypeIndex'])
            if short(parent)not in ('object','ValueType','Enum','MulticastDelegate')or short(parts[0])==short(parent):indices.append(owner['parentTypeIndex'])
        to,_=struct.unpack_from('<II',raw,8+19*8);offset=to+owner['index']*88;first=struct.unpack_from('<i',raw,offset+52)[0];count=struct.unpack_from('<H',raw,offset+76)[0];io,sz=struct.unpack_from('<II',raw,8+16*8)
        if count and (first<0 or (first+count)*4>sz):raise ValueError('Declaration interface table outside bounds')
        indices.extend(struct.unpack_from('<i',raw,io+(first+i)*4)[0]for i in range(count))
        if len(parts)==len(indices):header=start+' : '+', '.join(qualify(i,v,'base/interface')for i,v in zip(indices,parts))
        else:gaps.append(dict(member='base/interface',reason='Displayed base/interface count differs; original retained'))
    return header,block,rows,evidence,gaps


def event_contracts(raw, owner, methods):
    """v29 event add/remove ordinals, never inferred from matching names alone."""
    to,_=struct.unpack_from('<II',raw,8+19*8);start=struct.unpack_from('<i',raw,to+owner['index']*88+40)[0];count=struct.unpack_from('<H',raw,to+owner['index']*88+70)[0]
    eo,size=struct.unpack_from('<II',raw,8+3*8);so,ss=struct.unpack_from('<II',raw,8+2*8)
    if size%24 or eo+size>len(raw)or so+ss>len(raw)or count and(start<0 or(start+count)*24>size):raise ValueError('Event metadata outside source bounds')
    result={};used=set();tokens=set()
    for index in range(start,start+count):
        ni,ti,add,remove,raise_index,token=struct.unpack_from('<IiiiiI',raw,eo+index*24)
        if ni>=ss or token>>24!=0x14 or not token&0xffffff or token in tokens or add==remove or min(add,remove)<0 or raise_index!=-1:raise ValueError('Unsupported source event identity')
        tokens.add(token)
        end=raw.find(b'\0',so+ni,so+ss)
        if end<0:raise ValueError('Unterminated event name')
        name=raw[so+ni:end].decode('utf-8')
        if not re.fullmatch(r'[A-Za-z_]\w*',name)or name in result:raise ValueError('Unsupported source event name')
        accessors={}
        for kind,ordinal in [('add',add),('remove',remove)]:
            if not 0<=ordinal<len(methods)or ordinal in used:raise ValueError('Event accessor outside owner or repeated')
            row=methods[ordinal]
            if not re.search(r'\b'+kind+'_'+re.escape(name)+r'\(',row['signature']):raise ValueError('Event accessor source identity differs')
            used.add(ordinal);accessors[kind]=row['metadataMethodIndex']
        result[name]=dict(eventIndex=index,sourceTypeIndex=ti,token=f'0x{token:08x}',accessors=accessors)
    return result


def event_backing_fields(raw,metadata,owner,block,resolve_type):
    """Share declaration-side event backing names with typed field access."""
    to,_=struct.unpack_from('<II',raw,8+19*8)
    if not struct.unpack_from('<H',raw,to+owner['index']*88+70)[0]:return {}
    events=event_contracts(raw,owner,method_rows(metadata,owner,block));result={}
    for f in metadata['fields'][owner['fieldStart']:owner['fieldStart']+owner['fieldCount']]:
        event=events.get(f['name'])
        if event and resolve_type(f['typeIndex'])==resolve_type(event['sourceTypeIndex']):
            result[f['index']]=dict(target='recoveredEvent_'+f['name'],sourceEventIndex=event['eventIndex'],sourceEventToken=event['token'])
    return result


def event_accessor_reader(raw, metadata, blocks, registered_type, is_delegate):
    """Bind a call to its EventDef and both original accessor signatures."""
    from functools import lru_cache
    from .wasm_generic_facts import type_key

    parameters, size = struct.unpack_from('<II', raw, 8 + 10 * 8)

    @lru_cache(maxsize=512)
    def owner_events(index):
        owner = metadata['types'][index]
        return event_contracts(raw, owner, method_rows(metadata, owner, blocks[index]))

    @lru_cache(maxsize=2048)
    def read(index):
        method = metadata['methods'][index]
        owner = method['declaringType']
        operation, _, name = method['name'].partition('_')
        event = owner_events(owner).get(name)
        if not event or event['accessors'].get(operation) != index:
            raise ValueError('Event accessor does not match its declaring EventDef')
        handler = registered_type(event['sourceTypeIndex'])
        definition = handler.get('definition', handler)
        if (handler.get('byRef') or handler.get('pinned') or definition.get('typeKind') != 18
                or not is_delegate(definition['typeDefinitionIndex'])):
            raise ValueError('Event handler is not a managed delegate')
        for kind, mi in event['accessors'].items():
            accessor = metadata['methods'][mi]
            param = accessor['parameterStart']
            if (accessor['declaringType'] != owner or accessor['name'] != kind + '_' + name
                    or not accessor['flags'] & 0x800 or (accessor['flags'] ^ method['flags']) & 0x17
                    or accessor['genericContainerIndex'] >= 0 or accessor['parameterCount'] != 1
                    or param < 0 or (param + 1) * 12 > size):
                raise ValueError('Event accessor signatures differ from the declaring event')
            result = registered_type(accessor['returnTypeIndex'])
            param_type, = struct.unpack_from('<i', raw, parameters + 12 * param + 8)
            if (result.get('typeKind') != 1 or result.get('byRef') or result.get('pinned')
                    or type_key(registered_type(param_type)) != type_key(handler)):
                raise ValueError('Event accessor must take the declared delegate and return void')
        return dict(event, name=name, operation=operation, declaringTypeIndex=owner, static=bool(method['flags'] & 0x10),
                    declaringValueType=registered_type(metadata['types'][owner]['byvalTypeIndex'])['typeKind'] == 17)

    return read
