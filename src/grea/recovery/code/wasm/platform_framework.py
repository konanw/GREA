"""Prepare source-bound platform contracts and an explicitly scoped basic layer.

This is a candidate producer, not an SDK emulator or an automatic adoption step.
Unsupported calls throw; caller-reviewed bodies retain their evidence category.
"""
import argparse
import hashlib
import json
import re
import struct
from pathlib import Path

from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import decode_dump, source_evidence, pinned, declaration_method_name, native_signature, lift_integer_constant, lift_void_noop, lift_null_reference, lift_out_defaults

_NAME = r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*'
_LIFTS = {'integer-constant': lift_integer_constant, 'null-reference': lift_null_reference,
          'out-int-defaults': lift_out_defaults, 'void-noop': lift_void_noop}


def explicit_signature(signature):
    """Preserve defaults as evidence; never guess an illegal missing default."""
    defaults = [dict(parameter=m[1], sourceDefault=m[2]) for m in
                re.finditer(r'(\w+) = (""|True|False|-?\d+(?:\.\d+)?)', signature)]
    result = re.sub(r' = (""|True|False|-?\d+(?:\.\d+)?)', '', signature)
    if '=' in result or '\n' in result or not re.fullmatch(r'[^{};]+\([^()]*\)(?: \{ \}|;)', result):
        raise ValueError('Unsupported platform method declaration/default')
    if any(declaration_method_name(result).startswith(p) for p in ('get_', 'set_', 'op_', 'add_', 'remove_')):
        raise ValueError('Platform property/operator/event lowering is not supported')
    return result, defaults


def classify(body, signature, wasm_type):
    results = [] if re.search(r'\bvoid\s+', signature) else [0x7f]
    if wasm_type['results'] != results:
        return None
    for kind, lift in _LIFTS.items():
        try:
            return kind, lift(body, {}, signature)
        except ValueError:
            pass
    return None


def _pin(base, pin):
    path = safe(base/pin['path'])
    if path.stat().st_size > 8*1024**2:
        raise ValueError('Platform review evidence exceeds budget')
    return pinned(path, pin['sha256'])


def generic_contract(raw, method, shape):
    """Verify unconstrained method parameters against v29, never infer from <T>."""
    index = method['genericContainerIndex']
    match = re.fullmatch(r'([A-Za-z_]\w*)<([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)>', shape['name'])
    if index < 0:
        if match:
            raise ValueError('Generic platform signature has no source container')
        return False
    if not match or match[1] != method['name']:
        raise ValueError('Generic platform method name disagrees with source')
    from grea.recovery.code.wasm.generic_declarations import method_parameters
    names = [n.strip() for n in match[2].split(',')]
    parameters = method_parameters(raw, method)
    if names != [p['name'] for p in parameters]:
        raise ValueError('Generic platform parameter name or arity differs')
    if any(p['constraintTypeIndices'] or p['flags'] for p in parameters):
        raise ValueError('Constrained platform generic methods require separate recovery')
    count = len(parameters)
    shape['genericConstraintsKnown'] = True
    shape['genericParameters'] = [dict(name=p['name'],position=p['position'],flags=0,constraints=[]) for p in parameters]
    shape.update(name=match[1], genericArity=count)
    return True


def interface_properties(raw, index, source, signatures):
    """Bind read-only interface properties through v29 property/getter indices."""
    type_offset, _ = struct.unpack_from('<II', raw, 8+19*8)
    start = struct.unpack_from('<i', raw, type_offset+index*88+44)[0]
    count = struct.unpack_from('<H', raw, type_offset+index*88+66)[0]
    if not count:
        return {}
    offset, size = struct.unpack_from('<II', raw, 8+4*8)
    strings, string_size = struct.unpack_from('<II', raw, 8+2*8)
    if size % 20 or offset+size > len(raw) or strings+string_size > len(raw) or start < 0 or start+count > size//20:
        raise ValueError('Interface property table outside source bounds')
    result = {}
    names = set()
    for at in range(start, start+count):
        name_index, getter, setter, attrs, token = struct.unpack_from('<IiiII', raw, offset+at*20)
        if name_index >= string_size:
            raise ValueError('Interface property name outside source strings')
        end = raw.find(b'\0', strings+name_index, strings+string_size)
        if end < 0:
            raise ValueError('Unterminated interface property name')
        name = raw[strings+name_index:end].decode('utf-8')
        if not re.fullmatch(r'[A-Za-z_]\w*', name) or name in names:
            raise ValueError('Invalid or duplicate interface property name')
        if setter != -1 or not 0 <= getter < source['methodCount'] or getter in result or attrs or token >> 24 != 0x17:
            raise ValueError('Only distinct source read-only interface properties are supported')
        match = re.fullmatch(r'public abstract (.+) get_'+re.escape(name)+r'\(\);', signatures[getter])
        if not match or match[1] == 'void':
            raise ValueError('Interface property getter identity differs')
        names.add(name)
        result[getter] = dict(declaration=match[1]+' '+name+' { get; }', propertyIndex=at, token=f'0x{token:08x}')
    return result


def prepare(args):
    manifest=safe(args.manifest);raw=manifest.read_bytes()
    if len(raw)>8*1024**2 or hashlib.sha256(raw).hexdigest()!=args.expected_manifest:
        raise ValueError('Platform framework request identity or budget differs')
    spec=json.loads(raw);selections=spec.get('types',[])
    if spec.get('schemaVersion')!=1 or spec.get('scope')!='interfaces-and-basic-implementation' or not 1<=len(selections)<=64:
        raise ValueError('Expected explicit interfaces-and-basic-implementation scope and 1..64 types')
    indices=[x['typeIndex'] for x in selections]
    if any(type(i)is not int or i<0 for i in indices) or len(set(indices))!=len(indices):
        raise ValueError('Type selections must be distinct nonnegative indices')
    imports=spec.get('usingNamespaces',[])
    if len(imports)>64 or len(set(imports))!=len(imports) or any(not re.fullmatch(_NAME,n)for n in imports):
        raise ValueError('Invalid namespace imports')
    framework_interfaces = spec.get('frameworkInterfaces', [])
    if not isinstance(framework_interfaces, list) or len(framework_interfaces)>1 or any(n!='System.IDisposable' for n in framework_interfaces):
        raise ValueError('Only explicit System.IDisposable framework interface is supported')
    used_framework_interfaces = set()
    metadata,declared,fields,functions=source_evidence(manifest.parent,spec,set(indices))
    metadata_raw=pinned(safe(manifest.parent/spec['metadata']['path']),spec['metadata']['sha256'])
    dump=decode_dump(pinned(safe(manifest.parent/spec['dump']['path']),spec['dump']['sha256']))
    blocks={}
    for block in re.split(r'^// Namespace: ',dump,flags=re.M)[1:]:
        match=re.search(r'^(.*) // TypeDefIndex: (\d+)$',block,re.M)
        if match and int(match[2])in indices:blocks[int(match[2])]=(block.splitlines()[0],match[1],block)
    if set(blocks)!=set(indices):raise ValueError('Missing selected source type declarations')
    by_ordinal={(index,ordinal):(name,sig,slot)for(name,index,sig),(slot,ordinal)in declared.items()}
    reviews=spec.get('reviewedMethods',[]);unsupported=spec.get('unsupportedMethods',[])
    if len(reviews)>4096 or len(unsupported)>4096:raise ValueError('Platform method policy budget exceeded')
    review_by={x['metadataMethodIndex']:x for x in reviews}
    if len(review_by)!=len(reviews) or len(set(unsupported))!=len(unsupported) or set(review_by)&set(unsupported):
        raise ValueError('Duplicate or conflicting platform method policy')
    if any(type(i)is not int or i<0 for i in list(review_by)+unsupported):raise ValueError('Invalid platform method policy index')
    for review in reviews:
        if review.get('implementationKind', 'source-reconstruction') not in ('source-reconstruction', 'target-basic-adapter'):
            raise ValueError('Unknown platform reviewed implementation kind')
    seen_policy=set();assets=set();guids=set();payloads={};scripts=[];companions=[];records=[];interface_records=[];type_records=[];api_records=[];defaults=[]
    imports_text=''.join('using '+n+';\n'for n in imports)
    for selection in selections:
        index=selection['typeIndex'];source=metadata['types'][index];full=metadata['qualifiedNames'][index]
        namespace,header,block=blocks[index]
        decl=re.fullmatch(r'(public|internal) (class|interface|enum) ([A-Za-z_]\w*)(?: : (.+))?',header)
        if not decl or source['genericContainerIndex']>=0 or source['declaringIl2CppTypeIndex']>=0 or full!=selection['type']:
            raise ValueError('Only selected, nonnested, nongeneric plain platform types are supported')
        visibility,kind,name,parents=decl.groups()
        if (kind=='interface')!=bool(source['flags']&0x20) or (visibility=='public')!=bool(source['flags']&1):
            raise ValueError('Source type flags disagree with declaration')
        if kind=='class' and source['fieldCount']:
            raise ValueError('Stateful platform classes require a separate reviewed recovery')
        type_offset,_=struct.unpack_from('<II',metadata_raw,8+19*8)
        interface_start=struct.unpack_from('<i',metadata_raw,type_offset+index*88+52)[0]
        interface_count=struct.unpack_from('<H',metadata_raw,type_offset+index*88+76)[0]
        interface_offset,interface_bytes=struct.unpack_from('<II',metadata_raw,8+16*8)
        declared_parents=[]
        if interface_count:
            if interface_start<0 or (interface_start+interface_count)*4>interface_bytes:
                raise ValueError('Source interface range is invalid')
            for n in range(interface_count):
                byval=struct.unpack_from('<i',metadata_raw,interface_offset+(interface_start+n)*4)[0]
                matches=[t for t in metadata['types']if t['byvalTypeIndex']==byval]
                if len(matches)!=1 or not matches[0]['flags']&0x20:
                    raise ValueError('Source interface dependency was not selected exactly')
                parent=matches[0]
                if parent['index'] not in indices:
                    full_parent=parent['namespace']+'.'+parent['name']
                    if full_parent not in framework_interfaces or parent['genericContainerIndex']>=0 or parent['methodCount']!=1:
                        raise ValueError('Source interface dependency was not selected exactly')
                    method=metadata['methods'][parent['methodStart']]
                    if method['name']!='Dispose' or method['parameterCount']!=0 or not method['flags']&0x400:
                        raise ValueError('Framework Dispose source declaration differs')
                    if not re.search(r'// Namespace: System\npublic interface IDisposable // TypeDefIndex: '+str(parent['index'])+r'\n\{[^}]*public abstract void Dispose\(\);',dump):
                        raise ValueError('Framework IDisposable dump identity differs')
                    used_framework_interfaces.add(full_parent)
                declared_parents.append(matches[0]['name'])
        if declared_parents!=(parents.split(', ')if parents else[]):
            raise ValueError('Dump inheritance disagrees with raw source interface table')
        if kind=='class' and source['parentTypeIndex']>=0:
            parent=[t for t in metadata['types']if t['byvalTypeIndex']==source['parentTypeIndex']]
            if len(parent)!=1 or (parent[0]['namespace'],parent[0]['name'])!=('System','Object'):
                raise ValueError('Platform base class is not source System.Object')
        if parents:
            # No substitute base class. Every declared interface must be selected
            # in the same candidate and its exact declaration is emitted below.
            for parent in parents.split(', '):
                if parent=='IDisposable' and 'System.IDisposable' in used_framework_interfaces:
                    continue
                choices=[i for i,(ns,h,b)in blocks.items() if re.fullmatch(r'(?:public|internal) interface '+re.escape(parent)+r'(?: : .+)?',h)]
                if len(choices)!=1:raise ValueError('Platform inheritance requires an exact selected plain interface')
        asset=selection['asset'];relative=Path(asset);guid=selection['guid']
        if relative.is_absolute() or '..'in relative.parts or '\\'in asset or not asset.startswith('Assets/Game/Scripts/') or relative.as_posix()!=asset or relative.name!=name+'.cs' or asset.casefold() in assets:
            raise ValueError('Invalid or duplicate platform source destination')
        if not re.fullmatch('[a-f0-9]{32}',guid) or guid in guids:raise ValueError('Invalid or duplicate platform GUID')
        if not isinstance(selection.get('targetAssembly'),str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*',selection['targetAssembly']):raise ValueError('Explicit target assembly mapping required')
        assets.add(asset.casefold());guids.add(guid);members=[];methods=[];target_header=header
        signatures=re.findall(r'// RVA: (?:0x[0-9A-Fa-f]+|-1)[^\n]*\n\s*([^\n]+)',block)
        if len(signatures)!=source['methodCount']:raise ValueError('Incomplete source method declaration set')
        properties=interface_properties(metadata_raw,index,source,signatures) if kind=='interface' else {}
        if kind=='enum':
            from grea.recovery.code.wasm.owner_declarations import enum_members
            underlying_name,constants=enum_members(metadata,source,name,block)
            underlying=(None,underlying_name)
            target_header+=' : '+underlying_name;members=[f'{n}={v},'for n,v in constants]
        for ordinal,sig in enumerate(signatures):
            mi=source['methodStart']+ordinal;m=metadata['methods'][mi]
            if m['declaringType']!=index or m['name']!=declaration_method_name(sig):raise ValueError('Source method ordinal/name differs')
            clean,optional=(sig,[]) if ordinal in properties else explicit_signature(sig);defaults +=[dict(type=full,metadataMethodIndex=mi,**x)for x in optional]
            if bool(m['flags']&0x10)!=bool(re.search(r'\bstatic\b',sig)):
                raise ValueError('Source method static flag differs from declaration')
            signature_for_check=sig[:-1]+' { }' if sig.endswith(';') else sig
            shape=native_signature(dict(guid=guid,type=full),dict(signature=signature_for_check,metadataMethodIndex=mi))
            generic = generic_contract(metadata_raw, m, shape)
            if len(shape['parameters'])!=m['parameterCount']:
                raise ValueError('Source method parameter count differs from declaration')
            shape.update(targetAssembly=selection['targetAssembly'],sourceFlags=m['flags'])
            api_records.append(shape)
            record=dict(type=full,typeIndex=index,assembly=selection['targetAssembly'],metadataMethodIndex=mi,name=m['name'],signature=sig,token=m['token'])
            if kind=='interface':
                if not m['flags']&0x400 or not sig.startswith('public abstract ')or not sig.endswith(';'):raise ValueError('Expected source abstract interface method')
                if ordinal in properties:
                    if not m['flags']&0x800:raise ValueError('Interface getter lacks source SpecialName flag')
                    record['property']=properties[ordinal]
                members.append(properties[ordinal]['declaration'] if ordinal in properties else clean.replace('public abstract ',''));interface_records.append(dict(record,asset=asset));continue
            if generic:
                if mi not in unsupported:
                    raise ValueError('Generic platform implementation requires explicit unsupported policy')
                seen_policy.add(mi)
                code='throw new System.NotSupportedException("Platform integration is outside the approved basic implementation: '+m['name']+'");'
                records.append(dict(record,kind='platform-out-of-scope',source=code,sourceRestored=False,genericDeclaration=True))
                members.append(clean[:-3]+'{ '+code+' }')
                continue
            if (index,ordinal)not in by_ordinal:raise ValueError('Platform implementation requires addressed source methods')
            owner,exact,slot=by_ordinal[index,ordinal]
            if owner!=full or exact!=sig:raise ValueError('Source declaration identity differs')
            fn,module,module_sha=functions.get(slot,(None,None,None))
            if fn is None:raise ValueError('Platform method body unavailable')
            body=module[fn['offset']:fn['offset']+fn['bytes']]
            record.update(slot=slot,segmentSha256=module_sha,functionIndex=fn['functionIndex'],sha256=fn['sha256'],bodyHex=body.hex())
            lifted=classify(body,sig,fn['typeSignature'])
            if mi in unsupported:
                seen_policy.add(mi);category='platform-out-of-scope';code='throw new System.NotSupportedException("Platform integration is outside the approved basic implementation: '+m['name']+'");'
            elif mi in review_by:
                seen_policy.add(mi);review=review_by[mi]
                if review['sha256']!=fn['sha256']:raise ValueError('Reviewed method body identity differs')
                code=_pin(manifest.parent,review['implementation']).decode('utf-8');_pin(manifest.parent,review['evidence'])
                category='target-basic-adapter' if review.get('implementationKind')=='target-basic-adapter' else 'caller-reviewed';record['review']=review
            elif m['name']=='.ctor' and sig=='public void .ctor() { }'and body==bytes.fromhex('00010b'):
                category='empty-constructor';code=''
            elif lifted:
                category,code=lifted
            else:raise ValueError('Unreviewed platform behavior: '+str(mi))
            if not code.strip() and category!='empty-constructor':raise ValueError('Empty reviewed implementation is not an identified constructor')
            record.update(kind=category,source=code,sourceRestored=category not in ('platform-out-of-scope','target-basic-adapter'));records.append(record)
            emitted=clean.replace('void .ctor',name)
            method={k:record[k]for k in ('signature','slot','metadataMethodIndex','sha256','segmentSha256','functionIndex','token')}
            if category in _LIFTS:method['lift']=category;content=f'/*wasm:{mi}*/'
            else:content=code
            members.append(emitted[:-3]+'{ '+content+' }')
            if record['sourceRestored']:methods.append(method)
        if kind=='class'and not methods:raise ValueError('Platform class requires at least one source-bound implementation')
        text='// Source namespace/type retained; scoped platform candidate.\n// Platform SDK service completion is not claimed.\n'+imports_text+('namespace '+namespace+' {\n' if namespace else '')+target_header+' {\n'+'\n'.join('    '+s for s in members)+'\n}\n'+('}\n' if namespace else '')
        final=text
        for record in records:
            if record['typeIndex']==index and record['kind']in _LIFTS:final=final.replace(f"/*wasm:{record['metadataMethodIndex']}*/",record['source'])
        filename='templates/'+asset;meta='fileFormatVersion: 2\nguid: '+guid+'\n';payloads[filename]=text.encode();payloads[filename+'.meta']=meta.encode()
        row=dict(asset=asset,guid=guid,translation=filename,after=hashlib.sha256(final.encode()).hexdigest(),metaTranslation=filename+'.meta',metaSha256=hashlib.sha256(meta.encode()).hexdigest())
        if methods:scripts.append(dict(row,type=full,typeIndex=index,before=None,create=True,templateSha256=hashlib.sha256(text.encode()).hexdigest(),methods=methods))
        else:companions.append(dict(row,role='reviewed-runtime-support'))
        type_records.append(dict(type=full,typeIndex=index,asset=asset,guid=guid,targetAssembly=selection['targetAssembly'],declaredMethods=source['methodCount'],kind=kind,isPublic=visibility=='public',sourceParentNames=parents,sourceFields=source['fieldCount'],enumUnderlying=underlying[1]if kind=='enum'else None,enumNames=[n for n,v in constants]if kind=='enum'else [],enumValues=[int(v)for n,v in constants]if kind=='enum'else []))
    if seen_policy!=set(review_by)|set(unsupported):raise ValueError('Unused method policy outside selected class scope')
    if used_framework_interfaces!=set(framework_interfaces):raise ValueError('Unused framework interface policy')
    pins={k:spec[k]for k in ('metadata','dump','segments')}
    # Resolve source pins before moving the overlay into the new output directory.
    for pin in [pins['metadata'],pins['dump'],*pins['segments']]:pin['path']=str(safe(manifest.parent/pin['path']))
    output=new_output(args.output,[manifest]);
    for relative,data in payloads.items():p=output/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
    overlay=dict(pins,scripts=scripts,companions=companions);write_json(output/'overlay.json',overlay)
    expected=[native_signature(s,m)for s in scripts for m in s['methods']]
    write_json(output/'expected-method-signatures.json',dict(methods=expected))
    write_json(output/'expected-platform-api.json',dict(methods=api_records,types=type_records))
    report=dict(schemaVersion=1,scope=spec['scope'],request=dict(path=str(manifest),sha256=args.expected_manifest),types=type_records,methods=records,interfaces=interface_records,frameworkInterfaces=framework_interfaces,optionalDefaults=defaults,sourceMethods=sum(r['sourceRestored']for r in records),targetBasicMethods=sum(r['kind']=='target-basic-adapter'for r in records),unsupportedPlatformMethods=len(unsupported),abstractDeclarations=len(interface_records),sourceExecuted=False,projectChanged=False,native='not_run',platformSDK='not_integrated',limitations=['Fieldless nonnested classes, interfaces with verified read-only properties, and byte/int enums only. Framework inheritance is limited to explicitly requested System.IDisposable; class properties, setters, events and stateful SDK adapters require separate recovery.','Unconstrained generic method declarations are source-checked; class implementations require explicit unsupported policy and are never counted as recovered bodies.','Reviewed source reconstructions are not automatically proved by this producer. Explicit target-basic-adapter reviews are separate target implementations, excluded from source counts and recovered-method overlays.','Target assemblies and namespace imports are explicit mappings; Unity compilation and exact signature verification remain required.','Unsupported entries throw NotSupportedException and are excluded from restored method counts.','Original optional defaults are recorded; emitted methods require explicit arguments.'])
    write_json(output/'platform-framework.json',report)
    return dict(status='prepared',sourceMethods=report['sourceMethods'],targetBasicMethods=report['targetBasicMethods'],abstractDeclarations=len(interface_records),unsupportedPlatformMethods=len(unsupported),types=len(type_records),overlay=str(output/'overlay.json'),report=str(output/'platform-framework.json'),native='not_run',projectChanged=False)
