"""Validate ordinary explicit interface members against original declarations."""
import re,struct
from grea.recovery.code.wasm.wasm_state_ir import csharp_type


def methods(raw,metadata,owner,rows,resolver):
    explicit=[r for r in rows if not metadata['methods'][r['metadataMethodIndex']]['name'].startswith(('.', '<'))and '.'in metadata['methods'][r['metadataMethodIndex']]['name']]
    if not explicit:return {}
    interfaces={};seen=set();todo=[owner['index']]
    at,size=struct.unpack_from('<II',raw,8+16*8);po,ps=struct.unpack_from('<II',raw,8+10*8)
    while todo and len(seen)<128:
        i=todo.pop()
        if i in seen:continue
        seen.add(i);t=metadata['types'][i];start=t['interfacesStart'];count=t['interfacesCount']
        if count and(start<0 or(start+count)*4>size):raise ValueError('Explicit interface metadata outside bounds')
        for n in range(count):
            td=resolver.registered_type(struct.unpack_from('<i',raw,at+(start+n)*4)[0]);ti=td.get('typeDefinitionIndex')
            if ti is not None:
                if not metadata['types'][ti]['flags']&0x20:raise ValueError('Implemented source type is not an interface')
                interfaces[csharp_type(td['name'])]=ti;todo.append(ti)
    def signature(m):
        values=[csharp_type(resolver.registered_type(m['returnTypeIndex'])['name'])]
        for n in range(m['parameterCount']):
            i=m['parameterStart']+n
            if i<0 or(i+1)*12>ps:raise ValueError('Explicit interface parameter outside bounds')
            td=resolver.registered_type(struct.unpack_from('<i',raw,po+i*12+8)[0])
            if td.get('byRef'):raise ValueError('Explicit by-ref interface member requires separate lowering')
            values.append(csharp_type(td['name']))
        return values
    result={}
    for row in explicit:
        m=metadata['methods'][row['metadataMethodIndex']];qualifier,_,name=m['name'].rpartition('.')
        if not re.fullmatch(r'[A-Za-z_]\w*',name)or qualifier not in interfaces or m['flags']&0x177!=0x161 or m['genericContainerIndex']>=0:raise ValueError('Explicit interface member lacks original implementation identity')
        t=metadata['types'][interfaces[qualifier]]
        matches=[x for x in metadata['methods'][t['methodStart']:t['methodStart']+t['methodCount']]if x['name']==name and not x['flags']&0x10 and x['genericContainerIndex']<0 and signature(x)==signature(m)]
        if len(matches)!=1:raise ValueError('Explicit interface member signature differs')
        result[m['index']]=m['name']
    return result
