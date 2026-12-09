"""Bounded declaration closure from v29 metadata and covered WASM data.

Closure members are dependencies, never additional restored/adopted methods.
Missing generic bytes, assembly boundaries and budgets remain explicit gaps.
"""
from bisect import bisect_right
from collections import deque
import re
import struct


def expand(raw, metadata, dump, resolver, roots, config, *, body_edges=None):
    if not isinstance(config,dict) or set(config)-{'assemblies','maxTypes','maxMethods','includeTypes','providedTypeIndices'}:
        raise ValueError('Invalid declaration closure options')
    allowed=config.get('assemblies',[]);limit=config.get('maxTypes',1024);member_limit=config.get('maxMethods',32768)
    if not isinstance(allowed,list) or not 1<=len(allowed)<=64 or len(set(allowed))!=len(allowed) or any(not isinstance(x,str) or not re.fullmatch(r'[A-Za-z0-9_.-]+',x) for x in allowed):
        raise ValueError('Explicit bounded source assemblies required for declaration closure')
    if type(limit)is not int or not len(roots)<=limit<=4096 or type(member_limit)is not int or not 1<=member_limit<=32768:
        raise ValueError('Declaration closure budgets outside owner limits')
    images=sorted((int(start),name.removesuffix('.dll'))for name,start in re.findall(r'^// Image \d+: (.+) - (\d+)$',dump,re.M))
    if not images or images[0][0]!=0 or len({s for s,_ in images})!=len(images):raise ValueError('Unique source image ranges required')
    starts=[s for s,_ in images]
    def assembly(i):return images[bisect_right(starts,i)-1][1]
    if not set(allowed)<=set(n for _,n in images):raise ValueError('Unknown closure source assembly')
    types=metadata['types'];byval={t['byvalTypeIndex']:t['index']for t in types}
    provided=config.get('providedTypeIndices',[])
    if not isinstance(provided,list)or len(provided)>len(types)or len(set(provided))!=len(provided)or any(type(i)is not int or not 0<=i<len(types)for i in provided):
        raise ValueError('Distinct original provided dependency types required')
    provided=set(provided)
    if provided.intersection(roots):raise ValueError('Closure roots cannot also be provided dependencies')
    include=config.get('includeTypes',[])
    if not isinstance(include,list)or len(include)>limit or len(set(include))!=len(include)or any(type(i)is not int or not 0<=i<len(types)for i in include):
        raise ValueError('Distinct bounded explicit dependency TypeDefs required')
    if provided.intersection(include):raise ValueError('Explicit closure dependencies cannot also be provided')
    if any(assembly(i)not in allowed for i in roots):raise ValueError('Root owner lies outside allowed source assemblies')
    pairs=[struct.unpack_from('<II',raw,8+i*8)for i in range(31)];to,ts=pairs[19];ps,pb=pairs[10]
    if ts!=88*len(types) or pb%12:raise ValueError('Closure source table shape differs')
    selected=set(roots)|set(include);queue=deque(sorted(selected));edges=[];gaps=[];external={};members=sum(types[i]['methodCount']for i in selected)
    if len(selected)>limit:raise ValueError('Explicit dependencies exceed type budget')
    if members>member_limit:raise ValueError('Root methods exceed closure budget')
    def gap(owner,member,reason):gaps.append(dict(typeIndex=owner,member=member,reason=str(reason)))
    def add(owner,child,member):
        nonlocal members
        if not 0<=child<len(types):raise ValueError('Dependency TypeDef outside metadata')
        edges.append(dict(fromTypeIndex=owner,toTypeIndex=child,member=member))
        asm=assembly(child)
        if child in provided or asm not in allowed and child not in include:
            external[child]=dict(typeIndex=child,type=resolver.name(child),assembly=asm);return
        if child in selected:return
        if len(selected)>=limit or members+types[child]['methodCount']>member_limit:
            gap(owner,member,'Declaration closure budget reached: '+str(child));return
        selected.add(child);queue.append(child);members+=types[child]['methodCount']
    visits=0
    def pointer(owner,address,member,seen=()):
        nonlocal visits
        visits+=1
        if visits>32768:raise ValueError('Dependency type expansion budget exceeded')
        if not address or address in seen or len(seen)>=16:raise ValueError('Cyclic or absent dependency type')
        image=resolver.image;data=image.word(address);kind=(image.word(address+4)>>16)&255;seen=(*seen,address)
        if kind in (17,18):add(owner,data,member)
        elif kind in (15,16,29):pointer(owner,data,member+' element',seen)
        elif kind==21:
            # Preserve the available definition even when generic argument data
            # was moved to a runtime-only segment that the source lacks.
            pointer(owner,image.word(data),member+' generic definition',seen)
            inst=image.word(data+4);count=image.word(inst);argv=image.word(inst+4)
            if not 1<=count<=64:raise ValueError('Invalid dependency generic argument count')
            for n in range(count):pointer(owner,image.word(argv+n*4),member+' argument '+str(n),seen)
        elif kind not in (1,2,3,4,5,6,7,8,9,10,11,12,13,14,19,24,25,28,30):
            raise ValueError('Unsupported dependency type kind: '+str(kind))
    def reference(owner,index,member):
        try:
            image=resolver.image;count=image.word(resolver.registration+24);table=image.word(resolver.registration+28)
            if not 0<=index<count<=1000000:raise ValueError('Dependency registered type out of bounds')
            pointer(owner,image.word(table+index*4),member)
        except ValueError as error:gap(owner,member,error)
    while queue:
        owner=queue.popleft();t=types[owner]
        for edge in (body_edges or {}).get(owner,[]):add(owner,edge['typeIndex'],edge['member'])
        for key in ('parentTypeIndex','declaringIl2CppTypeIndex'):
            if t[key]>=0:reference(owner,t[key],key)
        for table,offset,count_offset,label in ((15,48,72,'nested'),(16,52,76,'interface')):
            start=struct.unpack_from('<i',raw,to+owner*88+offset)[0];count=struct.unpack_from('<H',raw,to+owner*88+count_offset)[0];at,size=pairs[table]
            if size%4 or count and (start<0 or(start+count)*4>size):raise ValueError('Dependency '+label+' table range differs')
            for n in range(count):
                index=struct.unpack_from('<i',raw,at+(start+n)*4)[0]
                if label=='nested':
                    if not 0<=index<len(types) or byval.get(types[index]['declaringIl2CppTypeIndex'])!=owner:raise ValueError('Nested dependency parent differs')
                    add(owner,index,'nested '+str(n))
                else:reference(owner,index,'interface '+str(n))
        for f in metadata['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]:reference(owner,f['typeIndex'],'field '+str(f['index']))
        for m in metadata['methods'][t['methodStart']:t['methodStart']+t['methodCount']]:
            reference(owner,m['returnTypeIndex'],'return '+str(m['index']))
            for n in range(m['parameterCount']):
                i=m['parameterStart']+n
                if i<0 or(i+1)*12>pb:raise ValueError('Dependency parameter outside metadata')
                reference(owner,struct.unpack_from('<i',raw,ps+i*12+8)[0],'parameter '+str(m['index'])+':'+str(n))
        from grea.recovery.code.wasm.generic_declarations import type_parameters, method_parameters
        for decl,fn in [(t,type_parameters)]+[(m,method_parameters)for m in metadata['methods'][t['methodStart']:t['methodStart']+t['methodCount']]]:
            for p in fn(raw,decl):
                for ti in p['constraintTypeIndices']:reference(owner,ti,'constraint '+p['name'])
    return dict(rootTypeIndices=sorted(roots),explicitDependencyTypeIndices=sorted(include),typeIndices=sorted(selected),dependencyTypeIndices=sorted(selected-set(roots)),sourceMethods=members,edges=edges,gaps=gaps,externalTypes=sorted(external.values(),key=lambda r:r['typeIndex']),complete=not gaps,claimsRestoredMethods=False,options=config)
