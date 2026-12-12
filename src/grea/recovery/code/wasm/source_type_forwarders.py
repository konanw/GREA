"""Explicit migration of duplicate enum declarations to their source assembly."""
import bisect,re,hashlib,json
from pathlib import Path
from grea.recovery.code.wasm.unity_method_overlay import pinned, owner_names
from grea.recovery.code.wasm.method_type_owners import ordinary_types


def enum_shape(raw,name):
    if ordinary_types(raw)!={name}:raise ValueError('Forwarder requires a single ordinary original enum')
    text=re.sub(r'//[^\n]*|/\*.*?\*/','',raw.decode(),flags=re.S)
    m=re.search(r'\bpublic enum '+re.escape(name.rsplit('.',1)[-1])+r'\s*:\s*(byte|sbyte|short|ushort|int|uint|long|ulong)\s*\{([^{}]*)\}',text)
    if not m:raise ValueError('Explicit enum backing type and members required')
    members={}
    for item in m[2].split(','):
        if not item.strip():continue
        v=re.fullmatch(r'\s*([A-Za-z_]\w*)\s*=\s*(-?(?:0x[\da-fA-F]+|\d+))\s*',item)
        if not v or v[1]in members:raise ValueError('Only explicit integral enum constants supported')
        members[v[1]]=int(v[2],16 if '0x'in v[2]else 10)
    if not members:raise ValueError('Enum members missing')
    return m[1],members


def prepare(project,out,rows,source,images,roots):
    from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29
    if not isinstance(rows,list)or len(rows)>32:raise ValueError('Bounded enum forwarding migrations required')
    if not rows:return []
    md=_metadata_v29(Path(source['metadata']['path']).read_bytes());result=[];seen=set()
    for row in rows:
        ti=row['typeIndex']
        if type(ti)is not int or not 0<=ti<len(md['types']):raise ValueError('Forwarder source type outside metadata')
        name='.'.join(x for x in owner_names(md['types'],[ti])[ti]if x);canonical=images[bisect.bisect_right([i for i,_ in images],ti)-1][1];source_rel=Path(row['from']['asset']);target_rel=Path(row['to']['asset'])
        for rel in (source_rel,target_rel):
            if rel.is_absolute()or '..'in rel.parts or '\\'in str(rel)or not str(rel).startswith('Assets/Game/Scripts/')or rel.suffix!='.cs'or any(p.is_symlink()for p in [project/rel,*(project/rel).parents]):raise ValueError('Invalid enum forwarding path')
        if source_rel in seen:raise ValueError('Repeated enum forwarding destination')
        seen.add(source_rel);target=project/target_rel;old=project/source_rel
        if target.parent==old.parent or not target.is_relative_to(project/Path(roots[canonical]['asset']).parent):raise ValueError('Canonical source assembly differs')
        before=pinned(old,row['from']['sha256']);canonical_raw=pinned(target,row['to']['sha256']);a=enum_shape(before,name);b=enum_shape(canonical_raw,name)
        if a!=b:raise ValueError('Cannot forward enum with different backing type or values')
        # The raw metadata owns the enum name. Original explicit values must also match dump.
        dump=Path(source['dump']['path']).read_text();match=re.search(r'^public enum '+re.escape(name.rsplit('.',1)[-1])+r' // TypeDefIndex: '+str(ti)+r'\n\{(.*?)^\}',dump,re.M|re.S)
        if not match:raise ValueError('Original enum declaration absent')
        underlying=re.search(r'public (\w+) value__;',match[1]);values={n:int(v,0)for n,v in re.findall(r'public const \w+ (\w+) = (-?(?:0x[\da-fA-F]+|\d+));',match[1])}
        if not underlying or (underlying[1],values)!=b:raise ValueError('Canonical enum differs from original source')
        assembly=json.loads((project/roots[canonical]['asset']).read_text())['name'];boundaries=[p for p in(project/'Assets').rglob('*.asmdef')if old.is_relative_to(p.parent)]
        if not boundaries:raise ValueError('Forwarding assembly absent')
        current=max(boundaries,key=lambda p:len(p.parts));refs=json.loads(current.read_text()).get('references',[])
        if assembly not in refs:raise ValueError('Forwarding assembly must already reference canonical source assembly')
        data=('[assembly: System.Runtime.CompilerServices.TypeForwardedTo(typeof(global::'+name+'))]\n').encode();cp=out/('forward-'+str(ti)+'.cs');cp.write_bytes(data);mp=Path(str(old)+'.meta');mb=mp.read_bytes();copy=out/('forward-'+str(ti)+'.cs.meta');copy.write_bytes(mb)
        result.append(dict(asset=str(source_rel),role='reviewed-runtime-support',before=row['from']['sha256'],after=hashlib.sha256(data).hexdigest(),translation=str(cp),metaTranslation=str(copy),metaSha256=hashlib.sha256(mb).hexdigest(),guid=re.search(rb'^guid: ([a-f0-9]{32})\r?$',mb,re.M)[1].decode(),sourceTypeForwarder=dict(typeIndex=ti,type=name,canonicalAssembly=canonical,canonicalSource=row['to'],sameEnumBackingAndValues=True)))
    return result
