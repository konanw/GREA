"""Generate complete source-bound record types and explicit data holders."""
import argparse
import hashlib
import json
import re
import struct
import time
from collections import defaultdict
from pathlib import Path

from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.unity_method_overlay import decode_dump, source_evidence, pinned, native_signature, declaration_method_name
from grea.recovery.code.wasm.wasm_code_sources import _scan_wasm
from grea.recovery.code.wasm.wasm_record_codec import BufferCall, LOADS, lift, decode
from grea.recovery.code.wasm.wasm_record_structures import RecordCall, entry_reads, initialize, lower, index_calls, data_initializer, array_touches, copy_fields
from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver

_NAME = r'[A-Za-z_]\w*'
_QUALIFIED = _NAME+r'(?:\.'+_NAME+r')*'


def prepare(args):
    started_at = time.monotonic()
    manifest = safe(args.manifest)
    if manifest.stat().st_size > 8*1024**2:
        raise ValueError('Record request exceeds budget')
    spec = json.loads(pinned(manifest,args.expected_manifest))
    selections = spec.get('types',[])
    if spec.get('schemaVersion') != 1 or not isinstance(selections,list) or not 1 <= len(selections) <= 8192:
        raise ValueError('Select 1..8192 source record types')
    indices = [row['typeIndex'] for row in selections]
    if any(type(i) is not int or i < 0 for i in indices) or len(set(indices)) != len(indices):
        raise ValueError('Distinct source type indices required')
    segments = spec.get('segments', [])
    if not isinstance(segments, list) or not 1 <= len(segments) <= 8:
        raise ValueError('Select 1..8 ordered source segments')
    sizes = [safe(manifest.parent/r['path']).stat().st_size for r in segments]
    if max(sizes) > 128*1024**2 or sum(sizes) > 256*1024**2:
        raise ValueError('Record source segments exceed budget')
    if any(safe(manifest.parent/spec[k]['path']).stat().st_size > 128*1024**2 for k in ('metadata','dump')):
        raise ValueError('Record metadata or declarations exceed budget')
    contracts = spec['contracts']
    if set(contracts) != {'readBuffer','writeBuffer','errorEnum','interfaces'}:
        raise ValueError('Explicit source record contracts required')
    dependencies = [contracts[k] for k in ('readBuffer','writeBuffer','errorEnum')] + contracts['interfaces']
    if not 4 <= len(dependencies) <= 11 or len({r['typeIndex'] for r in dependencies}) != len(dependencies):
        raise ValueError('Distinct bounded source contracts required')
    all_indices = set(indices) | {r['typeIndex'] for r in dependencies}
    if len(all_indices) != len(indices)+len(dependencies):
        raise ValueError('Record selections overlap support contracts')
    metadata, declared, _, functions = source_evidence(manifest.parent,spec,all_indices)
    raw_metadata = pinned(safe(manifest.parent/spec['metadata']['path']),spec['metadata']['sha256'])
    dump = decode_dump(pinned(safe(manifest.parent/spec['dump']['path']),spec['dump']['sha256']))
    blocks = {}
    for block in re.split(r'^// Namespace: ',dump,flags=re.M)[1:]:
        found = re.search(r'^(.*) // TypeDefIndex: (\d+)$',block,re.M)
        if found and int(found[2]) in all_indices:
            blocks[int(found[2])] = (block.splitlines()[0],found[1],block)
    if set(blocks) != all_indices:
        raise ValueError('Record or support source declaration missing')
    for row in selections+dependencies:
        if metadata['qualifiedNames'][row['typeIndex']] != row['type'] or not re.fullmatch(_QUALIFIED,row['type']):
            raise ValueError('Source contract type identity or spelling differs')
    error = contracts['errorEnum']['type']
    error_short = blocks[contracts['errorEnum']['typeIndex']][1].split(' // ')[0].split('enum ')[-1]
    if not re.fullmatch(r'public enum '+re.escape(error_short),blocks[contracts['errorEnum']['typeIndex']][1]):
        raise ValueError('Expected source error enum')
    enum_block = blocks[contracts['errorEnum']['typeIndex']][2]
    if not re.search(r'public int value__; // 0x0',enum_block):
        raise ValueError('Record error enum must have int32 backing')
    image = DataImage(); module_types = {}; modules = {}; input_paths = [manifest]
    for segment in spec['segments']:
        path = safe(manifest.parent/segment['path']); raw = pinned(path,segment['sha256']); image.add(raw);input_paths.append(path)
        # The source scanner validates the complete type/function sections.
        bodies,_,_ = _scan_wasm(raw)
        modules[segment['sha256']] = {b['functionIndex']:(b,raw) for b in bodies}
        module_types[segment['sha256']] = {b['typeIndex']:b['typeSignature'] for b in bodies}
    registration = spec['metadataRegistrationAddress']
    if type(registration) is not int or registration <= 0:
        raise ValueError('Source metadata registration address required')
    resolver = Resolver(image,metadata,registration,raw_metadata)
    offset_count, offset_table = image.word(registration+40),image.word(registration+44)
    if offset_count != len(metadata['types']) or not offset_table:
        raise ValueError('Source field-offset registration differs')
    by_ordinal = {(index,ordinal):(sig,slot) for (_,index,sig),(slot,ordinal) in declared.items()}
    runtime_helpers = defaultdict(dict); runtime_evidence=[]
    helpers = spec.get('runtimeHelpers', [])
    if not isinstance(helpers, list) or len(helpers) > 4*len(modules):
        raise ValueError('Runtime helper bindings exceed source module roles')
    for helper in helpers:
        module=helper['moduleSha256'];role=helper['role'];index=helper['functionIndex']
        if role not in ('initializeMetadata','newArray','newObject','arrayTypeCheck') or role in runtime_helpers[module]:
            raise ValueError('Unknown or duplicate runtime helper role')
        if type(index) is not int or module not in modules or index not in modules[module]:
            raise ValueError('Runtime helper is not a local function in the pinned source module')
        body,raw=modules[module][index]
        wanted=dict(params=[0x7f]*(2 if role in ('newArray','arrayTypeCheck')else 1),results=[]if role in ('initializeMetadata','arrayTypeCheck')else[0x7f])
        if body['sha256']!=helper['sha256'] or body['typeSignature']!=wanted:
            raise ValueError('Runtime helper body or ABI differs')
        evidence=helper['reviewedEvidence'];ep=safe(manifest.parent/evidence['path'])
        if ep.stat().st_size>1024**2 or not pinned(ep,evidence['sha256']).strip():
            raise ValueError('Runtime helper semantic review is required')
        runtime_helpers[module][role]=index;runtime_evidence.append(helper)
    record_calls=defaultdict(list); constructor_calls=defaultdict(lambda:defaultdict(dict));empty_constructors=set()
    selected_names={row['type'] for row in selections}
    for row in selections:
        owner=metadata['types'][row['typeIndex']]
        for ordinal in range(owner['methodCount']):
            if (owner['index'],ordinal) not in by_ordinal:continue
            sig,slot=by_ordinal[owner['index'],ordinal];body,raw,sh=functions.get(slot,(None,None,None))
            if not body:continue
            m=metadata['methods'][owner['methodStart']+ordinal]
            try:used=entry_reads(raw[body['offset']:body['offset']+body['bytes']],2 if m['name']=='.ctor'else 5)
            except ValueError:continue
            if m['name']=='.ctor' and sig=='public void .ctor() { }' and body['typeSignature']==dict(params=[0x7f]*2,results=[]):
                constructor_calls[sh][body['functionIndex']][row['type']]=1 in used
                try:
                    if decode(raw[body['offset']:body['offset']+body['bytes']])==[(0x0b,)]:empty_constructors.add(row['type'])
                except ValueError:pass
            if (m['name']not in ('pack','unpack') or m['parameterCount']!=3
                    or body['typeSignature']!=dict(params=[0x7f]*5,results=[0x7f])):continue
            call_parameters=sig.split('(',1)[1].split(')',1)[0].split(',')
            expected_buffer=contracts['readBuffer'if m['name']=='unpack'else'writeBuffer']['type'].rsplit('.',1)[-1]
            if (not sig.startswith('public '+error_short+' '+m['name']+'(')
                    or len(call_parameters)!=3 or any(len(p.strip().split())!=2 for p in call_parameters)
                    or call_parameters[0].strip().split()[0]!=expected_buffer
                    or call_parameters[1].strip().split()[0]!='uint'):continue
            record_calls[sh].append(RecordCall('direct',body['functionIndex'],0,row['type'],m['name'],3 in used,4 in used))
            for module,types in module_types.items():
                for tid,signature in types.items():
                    if signature==body['typeSignature']:record_calls[module].append(RecordCall('indirect',slot,tid,row['type'],m['name'],3 in used,4 in used))
    calls = defaultdict(list); helper_evidence = []
    for contract,direction in [('readBuffer','read'),('writeBuffer','write')]:
        ti = contracts[contract]['typeIndex']; owner = metadata['types'][ti]
        if not re.fullmatch(r'public class '+re.escape(owner['name']),blocks[ti][1]):
            raise ValueError('Buffer contract requires a plain source class')
        for ordinal in range(owner['methodCount']):
            if (ti,ordinal) not in by_ordinal:
                continue
            sig,slot = by_ordinal[ti,ordinal]
            pattern = (r'public '+re.escape(error_short)+r' ('+_NAME+r')\('
                       +(r'out ' if direction=='read' else '')
                       +r'(byte|short|ushort|int|uint|long|ulong|float|string) '+_NAME+r'(, int '+_NAME+r')?\) \{ \}')
            match = re.fullmatch(pattern,sig)
            if not match or bool(match[3]) != (match[2]=='string'):
                continue
            method = metadata['methods'][owner['methodStart']+ordinal]
            body,raw,sh = functions.get(slot,(None,None,None))
            if (not body or method['flags'] & 0x10 or method['flags'] & 7 != 6
                    or method['name'] != match[1] or method['parameterCount'] != 1+bool(match[3])):
                raise ValueError('Buffer operation has no source instance body')
            # Receiver, typed field/address, optional string limit, MethodInfo pointer.
            val = 0x7f if direction=='read' else {'long':0x7e,'ulong':0x7e,'float':0x7d}.get(match[2],0x7f)
            expected = dict(params=[0x7f,val]+([0x7f] if match[3] else [])+[0x7f],results=[0x7f])
            if body['typeSignature'] != expected:
                raise ValueError('Buffer WASM signature disagrees with source contract')
            calls[sh].append(BufferCall('direct',body['functionIndex'],0,direction,match[2],match[1],bool(match[3])))
            for module,types in module_types.items():
                for type_index,signature in types.items():
                    if signature == expected:
                        calls[module].append(BufferCall('indirect',slot,type_index,direction,match[2],match[1],bool(match[3])))
            helper_evidence.append(dict(type=contracts[contract]['type'],metadataMethodIndex=method['index'],signature=sig,slot=slot,moduleSha256=sh,functionIndex=body['functionIndex'],sha256=body['sha256']))
    if not helper_evidence:
        raise ValueError('No source-bound buffer operations')
    call_indices={sh:index_calls(calls[sh]+record_calls[sh])for sh in modules}
    output = new_output(args.output,input_paths+[safe(manifest.parent/spec[k]['path']) for k in ('metadata','dump')])
    scripts=[]; records=[]; blocked=[]; expected_methods=[]; seen_assets=set();seen_guids=set();type_dependencies={}
    parent_by_value = {t['byvalTypeIndex']:t for t in metadata['types']}
    table_start = struct.unpack_from('<I',raw_metadata,8+19*8)[0]
    interfaces_start,interfaces_bytes = struct.unpack_from('<II',raw_metadata,8+16*8)
    for selection in selections:
        ti=selection['typeIndex'];owner=metadata['types'][ti];namespace,header,block=blocks[ti]
        asset=selection['asset'];guid=selection['guid'];name=owner['name'];relative=Path(asset)
        if (relative.is_absolute() or '..' in relative.parts or '\\' in asset or relative.as_posix()!=asset
                or not asset.startswith('Assets/Game/Scripts/') or relative.name!=name+'.cs'
                or asset.casefold() in seen_assets or not re.fullmatch('[a-f0-9]{32}',guid) or guid in seen_guids
                or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*',selection['targetAssembly'])):
            raise ValueError('Invalid record destination, assembly or GUID')
        seen_assets.add(asset.casefold());seen_guids.add(guid)
        current_method=None
        try:
            data_holder=selection.get('dataHolder',False)
            if type(data_holder)is not bool:raise ValueError('dataHolder must be an explicit boolean')
            if (owner['genericContainerIndex']>=0 or owner['declaringIl2CppTypeIndex']>=0 or owner['flags']&0x20
                    or owner['flags']&7!=1
                    or not re.fullmatch(r'public class '+re.escape(name)+(r' : '+_QUALIFIED if not data_holder else ''),header)
                    or parent_by_value.get(owner['parentTypeIndex'],{}).get('name')!='Object'
                    or parent_by_value[owner['parentTypeIndex']]['namespace']!='System'):
                raise ValueError('Only plain nongeneric object-based record classes supported')
            start=struct.unpack_from('<i',raw_metadata,table_start+ti*88+52)[0]
            count=struct.unpack_from('<H',raw_metadata,table_start+ti*88+76)[0]
            if data_holder:
                if count or any(metadata['methods'][owner['methodStart']+i]['name']!='.ctor'for i in range(owner['methodCount'])):
                    raise ValueError('Data holder must have no source interfaces or non-constructor methods')
            else:
                if count!=1 or start<0 or (start+count)*4>interfaces_bytes:
                    raise ValueError('Expected one explicit source record interface')
                byval=struct.unpack_from('<i',raw_metadata,interfaces_start+start*4)[0]
                interface=parent_by_value.get(byval)
                if not interface or not interface['flags']&0x20 or interface['index'] not in {r['typeIndex']for r in contracts['interfaces']} or header.split(' : ')[1]!=interface['name']:
                    raise ValueError('Source record interface differs')
            fs=re.findall(r'^\s*public ([^\n;]+) ('+_NAME+r'); // 0x([0-9A-Fa-f]+)',block,re.M)
            source_fields=metadata['fields'][owner['fieldStart']:owner['fieldStart']+owner['fieldCount']]
            if len(fs)!=len(source_fields) or len(fs)>256 or not owner['methodCount']:
                raise ValueError('Incomplete or excessive record fields/methods')
            offsets=image.word(offset_table+ti*4);fields={};resolver.type_visits=0;dependencies_used=set()
            for n,((kind,field,offset),raw_field) in enumerate(zip(fs,source_fields)):
                actual=resolver.registered_type(raw_field['typeIndex']);offset=int(offset,16)
                attributes=image.word(actual['address']+4)&0xffff
                actual_kind=actual['name'];element=actual_kind.removesuffix('[]')
                if (actual_kind not in (kind,namespace+'.'+kind) or actual['byRef'] or attributes&0x10
                        or attributes&7!=6 or field!=raw_field['name'] or image.word(offsets+n*4)!=offset
                        or offset<8 or offset in fields):
                    raise ValueError('Record field type, flags or runtime offset differs/unsupported')
                if element not in LOADS and element not in selected_names:
                    raise ValueError('Record field dependency must be selected with its complete source type')
                if element in selected_names:dependencies_used.add(element)
                fields[offset]=(actual_kind,field)
            type_dependencies[selection['type']]=dependencies_used
            code=[];methods=[];type_records=[]
            for ordinal in range(owner['methodCount']):
                method=metadata['methods'][owner['methodStart']+ordinal]
                current_method=method['index']
                if ((ti,ordinal) not in by_ordinal or method['genericContainerIndex']>=0
                        or method['flags']&0x10 or method['flags']&7!=6):
                    raise ValueError('Missing or unsupported record method declaration')
                sig,slot=by_ordinal[ti,ordinal]
                if declaration_method_name(sig)!=method['name'] or method['declaringType']!=ti:
                    raise ValueError('Record method ordinal/name differs from metadata')
                parameters=sig.split('(',1)[1].split(')',1)[0]
                if method['parameterCount'] != (len(parameters.split(',')) if parameters.strip() else 0):
                    raise ValueError('Record parameter count differs from metadata')
                body,raw,sh=functions.get(slot,(None,None,None))
                if not body:
                    raise ValueError('Record method has no local source body')
                source=raw[body['offset']:body['offset']+body['bytes']]
                if method['name']=='.ctor':
                    ctor=re.fullmatch(r'public void \.ctor\(([^()]*)\) \{ \}',sig)
                    params=[p.strip().split() for p in parameters.split(',')]if parameters.strip()else[]
                    if (not ctor or any(len(p)!=2 or p[0]not in ('int','uint','string')for p in params)
                            or body['typeSignature']!=dict(params=[0x7f]*(2+len(params)),results=[])):
                        raise ValueError('Nonempty record constructor requires separate recovery')
                    param_start,param_bytes=struct.unpack_from('<II',raw_metadata,8+10*8)
                    for i,(kind,param_name) in enumerate(params):
                        pi=method['parameterStart']+i
                        if pi<0 or (pi+1)*12>param_bytes or resolver.registered_type(struct.unpack_from('<i',raw_metadata,param_start+pi*12+8)[0])['name']!=kind:
                            raise ValueError('Constructor parameter type differs from raw metadata')
                    target_sig='public '+name+'('+parameters+')'
                    try:empty=decode(source)==[(0x0b,)]
                    except ValueError:empty=False
                    if empty:lifted=dict(kind='empty-constructor',source='',operations=[])
                    else:
                        try:lifted=initialize(source,fields,runtime_helpers[sh],resolver.usage,constructor_calls[sh],empty_constructors) if not params else None
                        except ValueError:lifted=None
                        if lifted is None:lifted=data_initializer(source,fields,runtime_helpers[sh],resolver.usage,params)
                elif re.fullmatch(r'public void '+_NAME+r'\(ref '+re.escape(name)+' '+_NAME+r'\) \{ \}',sig) and body['typeSignature']==dict(params=[0x7f]*3,results=[]):
                    parameter=parameters.split()[-1];target_sig=sig[:-4].rstrip()
                    lifted=copy_fields(source,fields,runtime_helpers[sh],resolver.usage,selection['type'],parameter,empty_constructors)
                elif sig.startswith('public void ') and not re.search(r'\b(out|ref)\b',sig) and body['typeSignature']['results']==[]:
                    target_sig=sig[:-4].rstrip()
                    try:empty=decode(source)==[(0x0b,)]
                    except ValueError:empty=False
                    if empty:lifted=dict(kind='void-noop',source='return;',operations=[])
                    elif sig=='public void create() { }'and body['typeSignature']==dict(params=[0x7f]*2,results=[]):lifted=array_touches(source,fields)
                    else:raise ValueError('Unsupported source void record body')
                elif sig.startswith('public '+error_short+' ') and not re.search(r'\b(out|ref)\b',sig) and body['typeSignature']['results']==[0x7f]:
                    first=sig[sig.index('(')+1:].split(',')[0].split()
                    direction='read' if first and first[0]==metadata['types'][contracts['readBuffer']['typeIndex']]['name'] else 'write'
                    if not first or len(first)!=2:
                        raise ValueError('Unsupported record parameters')
                    temporary='greaResult'
                    while re.search(r'\b'+temporary+r'\b',sig):
                        temporary+='_'
                    try:lifted=lift(source,fields,calls[sh],direction,error_type=error_short,buffer_name=first[1],local_name=temporary)
                    except ValueError:
                        params=[p.strip().split() for p in parameters.split(',')]
                        if len(params)!=3 or any(len(p)!=2 for p in params) or re.search(r'\bgrea(?:Local|Label)\w*',sig):
                            raise ValueError('Unsupported structured record parameters')
                        lifted=lower(source,fields,calls[sh],record_calls[sh],direction,error_type=error_short,
                                     buffer_name=first[1],version_name=params[1][1],stack_name=params[2][1],call_index=call_indices[sh])
                    target_sig=sig[:-4].rstrip()
                    if lifted['kind'] in ('field-codec','structured-codec'):
                        wanted=contracts['readBuffer'if direction=='read'else'writeBuffer']['type'].rsplit('.',1)[-1]
                        parts=[p.strip().split() for p in parameters.split(',')]
                        if (first[0]!=wanted or method['parameterCount']!=3
                                or len(parts)!=3 or any(len(p)!=2 for p in parts) or parts[1][0]!='uint'
                                or body['typeSignature']!=dict(params=[0x7f]*5,results=[0x7f])):
                            raise ValueError('Record codec signature differs')
                else:
                    raise ValueError('Unsupported source record method')
                record=dict(type=selection['type'],typeIndex=ti,signature=sig,metadataMethodIndex=method['index'],token=method['token'],slot=slot,segmentSha256=sh,functionIndex=body['functionIndex'],sha256=body['sha256'])
                methods.append(record);type_records.append(dict(**record,**lifted));code.append('    '+target_sig+' { '+lifted['source']+' }')
            using=''if data_holder else ''.join('using '+n+';\n'for n in sorted({r['type'].rsplit('.',1)[0]for r in dependencies if '.'in r['type'] and r is not contracts['errorEnum']}))
            # The nested enum's declaring namespace is supplied by buffer contracts.
            text='// Generated from exact source fields, method bodies and buffer calls.\n'+using+('namespace '+namespace+' {\n' if namespace else '')+header+' {\n'+''.join('    public '+kind+' @'+field+';\n'for kind,field in fields.values())+'\n'.join(code)+'\n}\n'+('}\n' if namespace else '')
            target=output/'templates'/asset;target.parent.mkdir(parents=True,exist_ok=True);target.write_text(text, newline="\n");meta_path=Path(str(target)+'.meta');meta_path.write_text('fileFormatVersion: 2\nguid: '+guid+'\n', newline="\n")
            script=dict(asset=asset,guid=guid,create=True,before=None,type=selection['type'],typeIndex=ti,translation=str(target.relative_to(output)),after=hashlib.sha256(target.read_bytes()).hexdigest(),metaTranslation=str(meta_path.relative_to(output)),metaSha256=hashlib.sha256(meta_path.read_bytes()).hexdigest(),methods=methods)
            scripts.append(script);records.extend(type_records);expected_methods.extend(native_signature(script,m)for m in methods)
        except (ValueError,IndexError) as error_value:
            blocked.append(dict(type=selection['type'],typeIndex=ti,methods=owner['methodCount'],failedMethodIndex=current_method,reason=str(error_value)))
    # Never leave a generated parent referring to a refused child candidate.
    while True:
        generated={r['type']for r in scripts}
        refused=[r for r in scripts if type_dependencies[r['type']]-generated]
        if not refused:break
        for row in refused:
            blocked.append(dict(type=row['type'],typeIndex=row['typeIndex'],methods=len(row['methods']),reason='Record dependency was not completely generated'))
            (output/row['translation']).unlink();(output/row['metaTranslation']).unlink();scripts.remove(row)
    accepted={r['typeIndex']for r in scripts};records=[r for r in records if r['typeIndex']in accepted]
    expected_methods=[native_signature(row,m)for row in scripts for m in row['methods']]
    overlay={k:spec[k] for k in ('metadata','dump','segments')}
    for key in ('metadata','dump'):
        overlay[key]=dict(overlay[key],path=str(safe(manifest.parent/overlay[key]['path'])))
    overlay['segments']=[dict(r,path=str(safe(manifest.parent/r['path'])))for r in spec['segments']]
    overlay['scripts']=scripts
    write_json(output/'overlay.json',overlay);write_json(output/'expected-method-signatures.json',dict(methods=expected_methods))
    report=dict(schemaVersion=1,status='partial'if blocked else'prepared',request=dict(path=str(manifest),sha256=args.expected_manifest),generatedTypes=len(scripts),generatedMethods=len(records),blockedTypes=blocked,methods=records,bufferCalls=helper_evidence,runtimeHelperBindings=runtime_evidence,seconds=time.monotonic()-started_at,sourceExecuted=False,projectChanged=False,native='not_run',limitations=['Complete plain record types or explicit constructor-only data holders. Any unsupported member or dependency blocks the entire type; no throwing placeholders or fake success bodies.', 'Raw metadata field types/visibility, source runtime offsets, complete bodies and ordered segment call targets are checked. Existing buffer implementations, interface/enum contracts and target assembly ownership need independent adoption/native validation.', 'Finite control verification covers every possible first nonzero buffer result under the supported zero/nonzero instruction grammar; no claim of arbitrary WASM decompilation.', 'Typed structured lowering supports i32 conditions, loops, array addressing and source-bound nested calls. Fixed array/object constructors and same-field copies require pinned, caller-reviewed IL2CPP runtime helper bindings. Unsupported allocation shapes, unions, generic types, unknown calls and missing source bytes stay blocked. Original constant errors stay unchanged.', 'Generated candidates are not delivered or accepted merely by generation. Callers must exclude archive-only content before preparing source types.'])
    write_json(output/'record-code.json',report)
    return {k:report[k]for k in ('status','generatedTypes','generatedMethods','seconds','sourceExecuted','projectChanged','native')} | dict(report=str(output/'record-code.json'))
