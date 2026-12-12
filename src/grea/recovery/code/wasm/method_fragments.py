"""Export source-bound constant or instance-state members without inventing owners."""
import argparse
import hashlib
import json
import re
import struct

from grea.kernel.io import new_output, safe, write_json
from grea.recovery.code.wasm.unity_method_overlay import source_evidence, lift_integer_constant, declaration_method_name


_PARAMETER = re.compile(r'(bool|int|uint|string|byte\[\]|Object)\s+(@?[A-Za-z_]\w*)(?:\s*=\s*(True|False|-?\d+|null))?')


def member(signature, body):
    match = re.fullmatch(r'((?:(?:public|private|internal|protected|static|virtual|override|sealed)\s+)*)(bool|int|uint)\s+(\w+)\(([^()]*)\)\s*\{\s*\}', signature)
    if not match:
        raise ValueError('Unsupported primitive member signature')
    modifiers, result, name, args = match.groups()
    parameters, defaults = [], []
    for raw in args.split(',') if args.strip() else []:
        p = _PARAMETER.fullmatch(raw.strip())
        if not p:
            raise ValueError('Unsupported primitive member parameter')
        kind, field, default = p.groups()
        kind = 'UnityEngine.Object' if kind == 'Object' else kind
        parameters.append((kind, field))
        if default is not None:
            defaults.append(dict(parameter=field, sourceDefault=default))
    # Dump defaults can precede required parameters. Preserve them as evidence;
    # emitted members require explicit arguments, without guessing missing values.
    arguments = ', '.join(kind+' '+field for kind, field in parameters)
    if name.startswith('get_'):
        if parameters:
            raise ValueError('Indexed getters require a separate source contract')
        source = f'{modifiers}{result} {name[4:]} {{ get {{ {body} }} }}'
    else:
        source = f'{modifiers}{result} {name}({arguments}) {{ {body} }}'
    return source, result, arguments, defaults


def validate_parameters(raw, metadata, method, signature):
    arguments = signature.split('(', 1)[1].split(')', 1)[0]
    parts = arguments.split(',') if arguments.strip() else []
    if len(parts) != method['parameterCount']:
        raise ValueError('Dump parameter count disagrees with source metadata')
    for ordinal, argument in enumerate(parts):
        parameter = _PARAMETER.fullmatch(argument.strip())
        if parameter is None:
            raise ValueError('Unsupported primitive member parameter')
        if parameter[1] != 'Object':
            continue
        offset, size = struct.unpack_from('<II', raw, 8 + 10*8)
        index = method['parameterStart'] + ordinal
        if index < 0 or (index+1)*12 > size:
            raise ValueError('Source parameter table is incomplete')
        type_index = struct.unpack_from('<IIi', raw, offset+index*12)[2]
        matches = [t for t in metadata['types'] if t['byvalTypeIndex']==type_index]
        if len(matches)!=1 or (matches[0]['namespace'],matches[0]['name'])!=('UnityEngine','Object'):
            raise ValueError('Ambiguous Object parameter is not source UnityEngine.Object')


def prepare(args):
    manifest = safe(args.manifest)
    raw = manifest.read_bytes()
    if len(raw)>8*1024**2 or hashlib.sha256(raw).hexdigest()!=args.expected_manifest:
        raise ValueError('Method fragment request identity or budget differs')
    spec = json.loads(raw)
    from grea.recovery.code.wasm.source_adapter import expand
    spec=expand(spec,manifest.parent)
    if spec.get('profile') == 'instance-state-v1':
        if spec.get('schemaVersion') != 1: raise ValueError('Expected state fragment schemaVersion 1')
        from grea.recovery.code.wasm.state_fragments import prepare as prepare_state
        return prepare_state(args,spec)
    if 'profile' in spec: raise ValueError('Unknown method fragment profile')
    if 'unityEventCalls' in spec: raise ValueError('unityEventCalls requires the instance-state-v1 profile')
    selections = spec.get('methods', [])
    if spec.get('schemaVersion')!=1 or not 1<=len(selections)<=1024:
        raise ValueError('Expected 1..1024 explicit method selections')
    if any(type(i) is not int or i<0 for i in selections) or len(set(selections))!=len(selections):
        raise ValueError('Method selections must be distinct nonnegative indices')
    # Type ownership is derived from pinned metadata, not supplied by the caller.
    from grea.recovery.code.wasm.unity_method_overlay import pinned
    from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29
    metadata_raw = pinned(safe(manifest.parent/spec['metadata']['path']), spec['metadata']['sha256'])
    metadata = _metadata_v29(metadata_raw)
    if any(i>=len(metadata['methods']) for i in selections):
        raise ValueError('Method index outside source metadata')
    indices = {metadata['methods'][i]['declaringType'] for i in selections}
    metadata, declarations, fields, functions = source_evidence(manifest.parent, spec, indices)
    by_ordinal = {(owner, ordinal):(type_name, signature, slot) for (type_name,owner,signature),(slot,ordinal) in declarations.items()}
    rows, sources, probe = [], {}, ['// Isolated body verifier only; these are not original owner types.', 'public static class GreaRecoveredMethodBodies {']
    for i in selections:
        m = metadata['methods'][i];owner=m['declaringType'];ordinal=i-metadata['types'][owner]['methodStart']
        if (owner,ordinal) not in by_ordinal:
            raise ValueError('Selected method has no addressed source declaration')
        type_name, signature, slot = by_ordinal[owner,ordinal]
        if declaration_method_name(signature)!=m['name']:
            raise ValueError('Source declaration identity differs')
        body, module, module_sha = functions.get(slot, (None, None, None))
        if not body or body['typeSignature']['results'] != [0x7f]:
            raise ValueError('Selected constant requires an identified i32-returning WASM body')
        code = module[body['offset']:body['offset']+body['bytes']]
        lifted = lift_integer_constant(code, fields[type_name,owner], signature)
        validate_parameters(metadata_raw, metadata, m, signature)
        source, result, arguments, defaults = member(signature,lifted)
        relative=f'fragments/{i}.cs.txt'
        sources[relative]=f'// Source owner: {type_name}; typeIndex: {owner}; methodIndex: {i}\n// Member fragment only. Original hierarchy and other members are not emitted.\n{source}\n'
        probe.append(f'    public static {result} Method_{i}({arguments}) {{ {lifted} }}')
        rows.append(dict(type=type_name,typeIndex=owner,metadataMethodIndex=i,token=m['token'],signature=signature,slot=slot,segmentSha256=module_sha,functionIndex=body['functionIndex'],sha256=body['sha256'],bodyHex=code.hex(),lift='integer-constant',source=lifted,fragment=relative,optionalDefaults=defaults,argumentsEmitted='explicit-required',status='source-bound-fragment',targetIntegration='not_applied'))
    probe.append('}')
    out=new_output(args.output,[manifest])
    for name,content in sources.items():
        path=out/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(content,encoding='utf-8', newline="\n")
    (out/'GreaRecoveredMethodBodies.cs').write_text('\n'.join(probe)+'\n',encoding='utf-8', newline="\n")
    write_json(out/'method-fragments.json',dict(schemaVersion=1,source={k:spec[k]for k in ('metadata','dump','segments')},methods=rows,native='not_run',originalTypesEmitted=False,projectChanged=False,limitations=['Member fragments and isolated verifier only; no replacement owner types, inheritance, interfaces or business integration claimed.','Original optional defaults remain in evidence; emitted members require explicit arguments.']))
    return dict(status='prepared',methods=len(rows),sourceTypes=len(indices),report=str(out/'method-fragments.json'),native='not_run',projectChanged=False,originalTypesEmitted=False)
