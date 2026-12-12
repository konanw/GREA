"""Explicit, reviewed dependency API adaptations for a pinned target SDK.

These are target compatibility expressions, not additional recovered methods.
The source member identity and every review/target artifact must remain pinned.
"""
import re
import struct
from grea.kernel.io import safe
from grea.recovery.code.wasm.target_sources import declared,merge,missing
from grea.recovery.code.wasm.unity_method_overlay import owner_names,pinned
from grea.recovery.code.wasm.wasm_state_ir import csharp_type


def load(spec,base,raw,metadata,resolver):
    config=spec.get('targetApiBindings',{})
    if not isinstance(config,dict)or set(config)-{'methods','fields','sources'}:raise ValueError('Explicit target API method/field bindings required')
    def evidence(row):
        pins=row['evidence']
        if not isinstance(pins,list)or not 1<=len(pins)<=16:raise ValueError('Pinned target API review and SDK evidence required')
        for pin in pins:
            if not isinstance(pin,dict)or set(pin)!={'path','sha256'}:raise ValueError('Pinned target API evidence required')
            path=safe(base/pin['path'])
            if not 1<=path.stat().st_size<=128*1024**2:raise ValueError('Target API evidence budget exceeded')
            pinned(path,pin['sha256'])
        return dict(evidence=pins,compatibilityOnly=True)
    def rows(kind):
        rows=config.get(kind,[])
        if not isinstance(rows,list)or len(rows)>64:raise ValueError('Bounded target API bindings required')
        return rows
    methods={};fields={};po,ps=struct.unpack_from('<II',raw,8+10*8)
    for r in rows('methods'):
        if not isinstance(r,dict)or set(r)!={'metadataMethodIndex','declaringTypeIndex','name','parameters','result','expression','evidence'}:raise ValueError('Complete target API method contract required')
        i=r['metadataMethodIndex']
        if type(i)is not int or not 0<=i<len(metadata['methods'])or i in methods:raise ValueError('Distinct original target API methods required')
        m=metadata['methods'][i]
        if i in spec.get('methods',[])or m['declaringType']in spec.get('typeIndices',[]):raise ValueError('Target API binding must address a dependency, not an emitted source member')
        if m['declaringType']!=r['declaringTypeIndex']or m['name']!=r['name']or m['genericContainerIndex']>=0 or m['name'].startswith('.'):raise ValueError('Target API source method identity differs')
        actual=[]
        for n in range(m['parameterCount']):
            index=m['parameterStart']+n
            if index<0 or(index+1)*12>ps:raise ValueError('Target API source parameter outside metadata')
            td=resolver.registered_type(struct.unpack_from('<i',raw,po+index*12+8)[0])
            if td.get('byRef'):raise ValueError('Target API by-ref adaptation requires a separate contract')
            actual.append(csharp_type(td['name']))
        if actual!=r['parameters']or csharp_type(resolver.registered_type(m['returnTypeIndex'])['name'])!=r['result']:raise ValueError('Target API source signature differs')
        expression=r['expression']
        if not isinstance(expression,str)or not 1<=len(expression)<=2048 or any(x in expression for x in (';','\n','\r')):raise ValueError('Single target API expression required')
        placeholders=re.findall(r'\{([^{}]+)\}',expression)
        stripped=re.sub(r'\{[^{}]+\}','',expression)
        allowed={'receiver'}|{'arg'+str(n)for n in range(len(actual))}
        if '{'in stripped or '}'in stripped or not set(placeholders)<=allowed or len(set(placeholders))!=len(placeholders):raise ValueError('Target API expression placeholder identity differs')
        if bool(m['flags']&0x10)==('receiver'in placeholders):raise ValueError('Target API expression receiver differs')
        used=[int(x[3:])for x in placeholders if x.startswith('arg')]
        if used!=sorted(used):raise ValueError('Target API expression reorders original argument evaluation')
        methods[i]=dict(r,proof=dict(metadataMethodIndex=i,**evidence(r)))
    for r in rows('fields'):
        if not isinstance(r,dict)or set(r)!={'metadataFieldIndex','declaringTypeIndex','name','type','targetMember','evidence'}:raise ValueError('Complete target API field contract required')
        i=r['metadataFieldIndex'];ti=r['declaringTypeIndex']
        if type(i)is not int or not 0<=i<len(metadata['fields'])or i in fields or type(ti)is not int or not 0<=ti<len(metadata['types']):raise ValueError('Distinct original target API fields required')
        t=metadata['types'][ti];f=metadata['fields'][i]
        if not t['fieldStart']<=i<t['fieldStart']+t['fieldCount']or f['name']!=r['name']or csharp_type(resolver.registered_type(f['typeIndex'])['name'])!=r['type']:raise ValueError('Target API source field identity differs')
        if not re.fullmatch(r'[A-Za-z_]\w*',r['targetMember']):raise ValueError('Target API field requires a single target member')
        fields[i]=dict(r,proof=dict(metadataFieldIndex=i,**evidence(r)))
    def call(target,receiver,args):
        row=methods.get(target['metadataMethodIndex'])
        if row is None:return None
        if len(args)!=len(row['parameters']):raise ValueError('Bound target API call signature differs')
        values={'receiver':receiver,**{'arg'+str(i):v for i,v in enumerate(args)}}
        return dict(expression=re.sub(r'\{([^{}]+)\}',lambda m:'('+values[m[1]]+')',row['expression']),**row['proof'])
    return call,fields


def source_types(rows,base,types):
    """{type index: declared members} for the C# sources that stand in for dependency types.

    `rows` is `targetApiBindings.sources`: pinned C# files which together define their types
    completely. Every file must define at least one original type, and a type name must
    identify a single original type.
    """
    if not isinstance(rows,list)or not 1<=len(rows)<=256:raise ValueError('Bounded target source list required')
    surfaces=[];seen=set()
    for row in rows:
        if not isinstance(row,dict)or set(row)!={'path','sha256'}:raise ValueError('Pinned target source required')
        path=safe(base/row['path'])
        if path in seen or not 1<=path.stat().st_size<=4*1024**2:raise ValueError('Distinct bounded target sources required')
        seen.add(path);surfaces.append(declared(pinned(path,row['sha256']).decode('utf-8-sig')))
    names={}
    for index,name in owner_names(types,range(len(types))).items():names.setdefault('.'.join(filter(None,name)),[]).append(index)
    if any(not any(name in names for name in surface)for surface in surfaces):raise ValueError('Target source defines no original type')
    result={}
    for name,members in merge(surfaces).items():
        indices=names.get(name,[])
        if len(indices)>1:raise ValueError('Target source type name is ambiguous in the original: '+name)
        if indices:result[indices[0]]=dict(members,name=name)
    return result


def unavailable(spec,base,metadata):
    """A check for original methods the supplied target sources do not provide, or None when none are supplied.

    The check returns the reason for a metadata method index, or None when the method's type is
    not defined by a supplied source, the source declares the member, or a reviewed binding
    replaces the call.
    """
    config=spec.get('targetApiBindings',{})
    if 'sources'not in config:return None
    types=source_types(config['sources'],base,metadata['types'])
    if set(types)&(set(spec.get('typeIndices',[]))|{metadata['methods'][i]['declaringType']for i in spec.get('methods',[])}):raise ValueError('Target source must define a dependency type, not an emitted source type')
    bound={r['metadataMethodIndex']for r in config.get('methods',[])}
    def check(index):
        method=metadata['methods'][index];surface=types.get(method['declaringType'])
        if surface is None or index in bound:return None
        reason=missing(surface,method)
        return reason and 'Target source for '+surface['name']+' does not declare '+reason
    def field(type_index,name):
        """Is this field of a supplied type absent from its source (neither a field nor a property)?"""
        surface=types.get(type_index)
        return surface is not None and name not in surface['fields'] and name not in surface['properties']
    check.field=field
    return check
