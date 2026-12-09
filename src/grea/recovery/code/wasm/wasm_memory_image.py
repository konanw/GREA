"""Prove a bounded static initial memory image, never a runtime snapshot.

Unwritten bytes are zero only inside a source-defined memory. Imported memory
needs an explicit pinned loader review and a matching binary import/export edge.
"""
import hashlib
from grea.recovery.code.wasm.wasm_code_sources import _u32, _wasm_name, _limits
from grea.recovery.code.wasm.unity_method_overlay import pinned
from grea.kernel.io import safe


def memory_contract(raw):
    cursor=8;defined=[];imported=[];exports={};seen=set();start=False
    if raw[:8]!=b'\0asm\x01\0\0\0':raise ValueError('Expected WASM v1 memory source')
    def limits(at,end):
        flags,at=_u32(raw,at,end)
        if flags not in (0,1):raise ValueError('Only unshared wasm32 initial memory supported')
        minimum,at=_u32(raw,at,end);maximum=None
        if flags:maximum,at=_u32(raw,at,end)
        if minimum>65536 or maximum is not None and not minimum<=maximum<=65536:raise ValueError('Invalid wasm32 memory limits')
        return dict(minimum=minimum,maximum=maximum),at
    while cursor<len(raw):
        kind=raw[cursor];size,at=_u32(raw,cursor+1,len(raw));end=at+size;cursor=end
        if end>len(raw) or kind and kind in seen:raise ValueError('Invalid memory source sections')
        seen.add(kind)
        if kind==8:start=True
        if kind==2:
            count,at=_u32(raw,at,end)
            for _ in range(count):
                module,at=_wasm_name(raw,at,end);name,at=_wasm_name(raw,at,end);tag=raw[at];at+=1
                if tag==0:_,at=_u32(raw,at,end)
                elif tag==1:at=_limits(raw,at+1,end)
                elif tag==2:
                    lim,at=limits(at,end);imported.append(dict(module=module,name=name,**lim))
                elif tag==3:at+=2
                elif tag==4:_,at=_u32(raw,at+1,end)
                else:raise ValueError('Unknown source import kind')
        elif kind==5:
            count,at=_u32(raw,at,end)
            for _ in range(count):lim,at=limits(at,end);defined.append(lim)
        elif kind==7:
            count,at=_u32(raw,at,end)
            for _ in range(count):
                name,at=_wasm_name(raw,at,end);tag=raw[at];at+=1;index,at=_u32(raw,at,end)
                if tag==2:
                    if name in exports:raise ValueError('Duplicate memory export')
                    exports[name]=index
        if kind in (2,5,7) and at!=end:raise ValueError('Trailing memory contract bytes')
    if len(defined)+len(imported)!=1:raise ValueError('Exactly one source memory required')
    if start:raise ValueError('Source start function needs a separate memory-effects proof')
    return dict(defined=defined,imported=imported,exports=exports)


def enable_initial_memory(image, base, spec):
    contract=spec.get('staticMemoryInitialization')
    if contract is None:return
    if not isinstance(contract,dict) or set(contract)!={'definitionSegmentSha256','bindings','reviewedEvidence'}:raise ValueError('Explicit static initial memory contract required')
    segments=spec['segments'];definition=contract['definitionSegmentSha256']
    if not segments or definition!=segments[0]['sha256']:raise ValueError('Defined memory must precede imported data segments')
    review=contract['reviewedEvidence'];path=safe(base/review['path'])
    if path.stat().st_size>8*1024**2 or not pinned(path,review['sha256']).strip():raise ValueError('Pinned source loader memory review required')
    contracts={r['sha256']:memory_contract(pinned(safe(base/r['path']),r['sha256']))for r in segments}
    root=contracts[definition]
    if len(root['defined'])!=1 or root['imported']:raise ValueError('Initial memory definition is not source-owned')
    bindings=contract['bindings']
    if not isinstance(bindings,list) or len(bindings)!=len(segments)-1:raise ValueError('Each imported module needs exactly one memory binding')
    bound=set();size=root['defined'][0]['minimum']*65536
    for binding in bindings:
        if set(binding)!={'segmentSha256','importModule','importName','exportName'}:raise ValueError('Invalid source memory binding')
        sh=binding['segmentSha256'];module=contracts.get(sh)
        if sh==definition or sh in bound or not module or module['defined'] or len(module['imported'])!=1:raise ValueError('Unique imported memory binding required')
        imp=module['imported'][0]
        if (imp['module'],imp['name'])!=(binding['importModule'],binding['importName']) or root['exports'].get(binding['exportName'])!=0:raise ValueError('Source memory import/export identity differs')
        root_limit=root['defined'][0]
        if root_limit['minimum']<imp['minimum'] or imp['maximum']is not None and (root_limit['maximum']is None or root_limit['maximum']>imp['maximum']):raise ValueError('Imported memory limits disagree')
        bound.add(sh)
    if any(start+len(data)>size for start,data in image.ranges):raise ValueError('Active source data exceeds defined initial memory')
    image.initial_zero_size=size;image.cache.clear()
    image.initialization_evidence=dict(**contract,initialBytes=size,scope='Static initial image after ordered active data; not a runtime snapshot',sourceExecuted=False)
