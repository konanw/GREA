"""Batch source-owner candidate workspaces, with explicit missing behavior.

Candidate text never enters a Unity project automatically. Unknown bodies throw;
unsupported syntax stays as original evidence instead of guessed C# declarations.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

from grea.kernel.io import new_output, safe, write_json
from grea.recovery.code.wasm.review_bindings import resolve_review, review_addresses, shared_slots
from grea.recovery.code.wasm.review_members import apply_member_edits, read_member_edit, review_text
from grea.recovery.code.wasm.unity_method_overlay import decode_dump, pinned, source_declarations, source_evidence
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29
from grea.recovery.code.wasm.state_fragments import prepare as prepare_state
from grea.recovery.code.wasm.source_signatures import required_signature, split_arguments
from grea.recovery.code.wasm.owner_lowering import capture_dependencies, generated_field_name, generated_visibility


def render_owner(header, namespace, block, methods, bodies, *, properties=None, events=None, type_constraints="", method_constraints=None, nested=False, using_namespaces=(), generated_names=None, constructor_initializers=None, field_initializers=None, explicit_methods=None, constructor_guards=None):
    declaration = re.fullmatch(r'((?:public|internal|private|protected)(?: abstract| sealed| static)?) (class|struct|interface) ([A-Za-z_]\w*(?:<[^<>]+>)?)(?: : (.+))?', header)
    if not declaration:
        raise ValueError('Unsupported owner declaration; original retained')
    if declaration[1].split()[0]in ('private','protected')and not nested:raise ValueError('Nested visibility requires original owner context')
    kind=declaration[2];class_name=declaration[3].split('<')[0];method_constraints=method_constraints or {}
    constructor_initializers=constructor_initializers or {}
    field_initializers=field_initializers or {};seen_initializers=set()
    operator_names={r['signature'].split('(',1)[0].split()[-1]for r in methods}
    fields = []
    field_attributes=[]
    for line in block.splitlines():
        attr=re.fullmatch(r'\s*\[(ThreadStatic|NonSerialized|SerializeField)\]',line)
        if attr:
            field_attributes.append(attr[1]);continue
        match = re.fullmatch(r'\s*((?:public|private|internal|protected)(?: static| readonly| const)* [^;{}]+); // 0x[0-9A-Fa-f]+', line)
        if match:
            field = match[1]
            for event in events or {}:
                field=re.sub(r'\b'+re.escape(event)+r'$', 'recoveredEvent_'+event,field)
            if '*' in field.split('=',1)[0]:field='unsafe '+field
            field = re.sub(r'<(\w+)>k__BackingField', r'recoveredBacking_\1', field)
            if '<' in field.split()[-1] or '>' in field.split()[-1]:
                raise ValueError('Unsupported source field identifier')
            if 'ThreadStatic'in field_attributes and 'static'not in field.split():raise ValueError('ThreadStatic source field is not static')
            name=field.split()[-1]
            if name in field_initializers:
                if any(x in field.split()for x in ('static','const'))or '='in field:raise ValueError('Constructor initializer targets a non-instance declaration')
                expression=field_initializers[name]
                if isinstance(expression,dict):
                    value_factory='valueInitialization' in expression
                    helper='GreaInitializeField'+str(expression['metadataFieldIndex'])
                    if helper in block or type(expression['metadataFieldIndex']) is not int or expression['metadataFieldIndex']<0:
                        raise ValueError('Invalid guarded field initializer')
                    if value_factory:
                        result_type=field.rsplit(' ', 1)[0].split(' ', 1)[1].removeprefix('readonly ')
                    else:
                        result=expression['resultType']
                        if not re.fullmatch(r'[A-Za-z_]\w*(?:\.\w+)*',result):
                            raise ValueError('Invalid guarded field initializer')
                        result_type='global::'+result
                    fields.append('    private static '+result_type+' '+helper+'() {')
                    if value_factory:
                        fields.extend('        '+line for line in expression['valueInitialization'])
                    elif 'componentInitialization' in expression:
                        fields.append('        global::'+result+' value = default;')
                        fields.extend('        '+line for line in expression['componentInitialization'])
                        fields.append('        return value;')
                    else:
                        # Preserve class initialization even when typeof(T) is folded.
                        guard=expression['typeInitialization']
                        if not re.fullmatch(r'[A-Za-z_]\w*(?:\.\w+)*',guard):
                            raise ValueError('Invalid guarded field initializer')
                        fields.extend(['        global::System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(typeof(global::'+guard+').TypeHandle);',
                                       '        return '+expression['expression']+';'])
                    fields.append('    }')
                    expression=helper+'()'
                field+=' = '+expression;seen_initializers.add(name)
            fields.append('    ' + ''.join('['+a+'] 'for a in field_attributes) + field + ';')
        if line.strip() and not line.strip().startswith('['):field_attributes=[]
    # Constants must not disappear just because they have no runtime offset.
    if seen_initializers!=set(field_initializers):raise ValueError('Constructor initializer field declaration missing')
    for match in re.finditer(r'^\s*(public|private|internal|protected) const ([^;]+);$', block, re.M):
        value=re.sub(r'^(bool\s+\w+\s*=\s*)(True|False)$',lambda m:m[1]+m[2].lower(),match[2])
        value=re.sub(r'^(float\s+\w+\s*=\s*)([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)$',r'\1\2f',value)
        fields.append('    ' + match[1] + ' const ' + value + ';')
    output = ['// CANDIDATE ONLY. Unrestored methods throw; not an adoption or compile receipt.',
              'using System;', 'using System.Collections;', 'using System.Collections.Generic;',
              'using UnityEngine;', 'using UnityEngine.Events;', 'using UnityEngine.EventSystems;', 'using UnityEngine.UI;']
    output += ['using '+n+';'for n in using_namespaces]
    if namespace:
        output.append('namespace ' + namespace + ' {')
    if re.search(r'^\[Serializable\]$', block.split('// Fields')[0].split('// Methods')[0], re.M):
        output.append('[Serializable]')
    output += [header + (' '+type_constraints if type_constraints else '') + ' {', *fields]
    source_properties=properties
    properties = {}
    event_accessors={}
    missing = []
    for method in methods:
        index = method['metadataMethodIndex']
        signature = required_signature(method['signature'])
        if generated_names and index in generated_names:
            original,native=generated_names[index]
            signature=signature.replace(' '+original+'(', ' '+native+'(',1)
            if generated_visibility(original,3)==1:signature=re.sub(r'^(?:internal|protected) ', 'private ',signature)
        match = re.fullmatch(r'(.+?) ([^\s(<]+(?:<[^<>]*>)?)\((.*)\)(?: \{ \}|;)', signature)
        if not match:
            raise ValueError('Unsupported original method declaration')
        modifiers, name, parameters = match.groups()
        explicit=(explicit_methods or {}).get(index)
        if explicit:
            if name!=explicit or not modifiers.startswith('private '):raise ValueError('Explicit interface rendering identity differs')
            modifiers=modifiers.removeprefix('private ')
        if not explicit and not re.fullmatch(r'(?:\.ctor|\.cctor|[A-Za-z_]\w*(?:<[^<>]+>)?)', name):
            raise ValueError('Operators, explicit interfaces and generated names require separate owner lowering')
        abstract = 'abstract' in modifiers.split()
        # Candidate code must compile as managed code. Original extern declarations
        # remain in evidence; an explicit missing-body throw is not an SDK binding.
        if 'extern'in modifiers.split():modifiers=' '.join(w for w in modifiers.split()if w!='extern')
        if '*'in modifiers+parameters and 'unsafe'not in modifiers.split():modifiers='unsafe '+modifiers
        if kind=='interface':modifiers=modifiers.replace('public abstract ', '')
        body = bodies.get(index)
        if body is not None:
            for event in events or {}:body=re.sub(r'(\bthis\.@?)'+re.escape(event)+r'\b',r'\1recoveredEvent_'+event,body)
        if body is None and not abstract:
            missing.append(index)
            body = 'throw new System.NotSupportedException("GREA unrecovered source method ' + str(index) + '");'
        if name.startswith(('add_','remove_')):
            action,event=name.split('_',1)
            if events is None or events.get(event,{}).get('accessors',{}).get(action)!=index:raise ValueError('Event accessor lacks source event table binding')
            event_accessors.setdefault(event,{})[action]=(modifiers,parameters,body,abstract)
            continue
        if name.startswith(('get_', 'set_')):
            if source_properties is not None and source_properties.get(name[4:],{}).get('accessors',{}).get(name[:3])!=index:
                raise ValueError('Accessor lacks matching original property table entry')
            properties.setdefault(name[4:], {})[name[:3]] = (modifiers, body, abstract, parameters)
            continue
        if name in ('.ctor', '.cctor'):
            if not modifiers.endswith('void'):
                raise ValueError('Invalid source constructor result')
            modifiers = 'static' if name == '.cctor' else modifiers[:-4].strip()
            if kind == 'struct' and name == '.ctor' and ': this(' not in constructor_initializers.get(index,''):
                # Source struct constructors may leave fields at their zero value; C# 9 needs every field assigned.
                body = 'this = default; ' + body
            initializer = constructor_initializers.get(index, '')
            if constructor_guards and index in constructor_guards:
                # C# evaluates a delegating constructor's arguments before the base
                # constructor. A private tag keeps the public and serialized shape intact.
                tag = 'GreaBaseGuard' + str(index)
                if kind != 'class' or name != '.ctor' or initializer != ' : base()' or tag in block:
                    raise ValueError('Guarded constructor cannot preserve original base initialization')
                output.extend(['    private struct '+tag+' {',
                               '        internal static '+tag+' Run() { '+constructor_guards[index]+' return default; }',
                               '    }', '    private '+class_name+'('+tag+' _) : base() { }'])
                initializer = ' : this('+tag+'.Run())'
            output.append('    ' + modifiers + ' ' + class_name + '(' + parameters + ')'+initializer+' { ' + body + ' }')
        elif name.startswith('op_') and not (name in {'op_Equality','op_Inequality','op_LessThan','op_GreaterThan','op_LessThanOrEqual','op_GreaterThanOrEqual','op_True','op_False'} and {'op_Equality':'op_Inequality','op_Inequality':'op_Equality','op_LessThan':'op_GreaterThan','op_GreaterThan':'op_LessThan','op_LessThanOrEqual':'op_GreaterThanOrEqual','op_GreaterThanOrEqual':'op_LessThanOrEqual','op_True':'op_False','op_False':'op_True'}[name] not in operator_names):
            operators={'op_Addition':'+','op_Subtraction':'-','op_Multiply':'*','op_Division':'/','op_Modulus':'%','op_BitwiseAnd':'&','op_BitwiseOr':'|','op_ExclusiveOr':'^','op_LeftShift':'<<','op_RightShift':'>>','op_Equality':'==','op_Inequality':'!=','op_LessThan':'<','op_GreaterThan':'>','op_LessThanOrEqual':'<=','op_GreaterThanOrEqual':'>=','op_UnaryNegation':'-','op_UnaryPlus':'+','op_LogicalNot':'!','op_OnesComplement':'~','op_Increment':'++','op_Decrement':'--','op_True':'true','op_False':'false'}
            if not modifiers.startswith('public static '):raise ValueError('Operator must retain source public/static flags')
            if name in ('op_Implicit','op_Explicit'):
                declaration='public static '+name[3:].lower()+' operator '+modifiers[len('public static '):]
            elif name in operators:declaration=modifiers+' operator '+operators[name]
            else:raise ValueError('Unsupported source operator')
            output.append('    '+declaration+'('+parameters+') { '+body+' }')
        else:
            output.append('    ' + modifiers + ' ' + name + '(' + parameters + ')' + (' '+method_constraints[index] if method_constraints.get(index) else '') + (';' if abstract else ' { ' + body + ' }'))
    for name, accessors in event_accessors.items():
        if set(accessors)!={'add','remove'}:raise ValueError('Incomplete source event pair')
        am,ap,ab,aa=accessors['add'];rm,rp,rb,ra=accessors['remove']
        if am!=rm or ap!=rp or aa!=ra or not am.endswith('void')or not ap.endswith(' value'):raise ValueError('Source event accessor shapes differ')
        output.append('    '+am[:-4]+'event '+ap[:-6]+' '+name+(';'if aa else' { add { '+ab+' } remove { '+rb+' } }'))
    for name, accessors in properties.items():
        if 'get' not in accessors:
            if source_properties is None:
                raise ValueError('Write-only properties require source property table validation')
            sm,sb,sa,sp=accessors['set'];parts=split_arguments(sp)
            if len(parts)!=1 or not parts[0].endswith(' value') or not sm.endswith('void'):
                raise ValueError('Unsupported write-only accessor signature')
            modifiers=sm[:-4]+parts[0][:-6];text='    '+modifiers+' '+name+' { set'+(';' if sa else ' { '+sb+' }')
        else:
            modifiers,body,abstract,gp=accessors['get']
            propname=name
            if gp:
                if name!='Item' or source_properties is None:raise ValueError('Indexer lacks original property binding')
                propname='this['+gp+']'
                if 'set'in accessors and split_arguments(accessors['set'][3])!=split_arguments(gp)+[modifiers.split()[-1]+' value']:raise ValueError('Indexer getter/setter arguments differ')
            text = '    ' + modifiers + ' ' + propname + ' { get' + (';' if abstract else ' { ' + body + ' }')
            if 'set' in accessors:
                sm,sb,sa,sp=accessors['set'];visibility=sm.split()[0]
                prefix='' if kind=='interface' or visibility==modifiers.split()[0] else visibility+' '
                text += ' '+prefix+'set'+(';' if sa else ' { '+sb+' }')
        output.append(text+' }')
    output.append('}')
    if namespace:
        output.append('}')
    return '\n'.join(output) + '\n', missing


def prepare(args, *, receiver_owners=None):
    manifest = safe(args.manifest)
    raw = manifest.read_bytes()
    if len(raw) > 8*1024**2 or hashlib.sha256(raw).hexdigest() != args.expected_manifest:
        raise ValueError('Owner request identity or budget differs')
    spec = json.loads(raw)
    from grea.recovery.code.wasm.source_adapter import expand
    spec=expand(spec,manifest.parent)
    declarations_only=spec.get('declarationsOnly',False)
    if type(declarations_only)is not bool:raise ValueError('declarationsOnly must be boolean')
    if declarations_only and any(spec.get(k) for k in ('bodyMethodIndices','reviewedMethods','externalMethodSurfaces')):
        raise ValueError('Declaration-only dependencies cannot include implementations or platform surfaces')
    indices = spec.get('typeIndices', [])
    if spec.get('schemaVersion') != 1 or not isinstance(indices, list) or not 1 <= len(indices) <= 1024 or any(type(i) is not int or i < 0 for i in indices) or len(indices) != len(set(indices)):
        raise ValueError('Expected 1..1024 distinct source owner indices')
    md_raw = pinned(safe(manifest.parent/spec['metadata']['path']), spec['metadata']['sha256'])
    md = _metadata_v29(md_raw)
    if any(i >= len(md['types']) for i in indices):
        raise ValueError('Owner outside source metadata')
    closure=None
    if 'dependencyClosure' in spec:
        from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver
        from grea.recovery.code.wasm.owner_dependencies import expand
        image=DataImage()
        for segment in spec['segments']:image.add(pinned(safe(manifest.parent/segment['path']),segment['sha256']))
        from grea.recovery.code.wasm.wasm_memory_image import enable_initial_memory
        enable_initial_memory(image,manifest.parent,spec)
        resolver=Resolver(image,md,spec['metadataRegistrationAddress'],md_raw)
        dump=decode_dump(pinned(safe(manifest.parent/spec['dump']['path']),spec['dump']['sha256']))
        from grea.recovery.code.wasm.method_dependencies import from_reports
        body_edges=from_reports(manifest.parent,spec,md)
        closure=expand(md_raw,md,dump,resolver,indices,spec['dependencyClosure'],body_edges=body_edges)
        indices=closure['typeIndices']
    ids = [m['index'] for i in indices for m in md['methods'][md['types'][i]['methodStart']:md['types'][i]['methodStart']+md['types'][i]['methodCount']]]
    if len(ids) > 32768:
        raise ValueError('Owner method budget exceeded')
    reviews = spec.get('reviewedMethods', [])
    if not isinstance(reviews, list) or len(reviews) > 4096 or len({r['metadataMethodIndex'] for r in reviews}) != len(reviews):
        raise ValueError('Distinct bounded reviewed methods required')
    shared = shared_slots(reviews)
    md, declarations, _, functions = source_evidence(manifest.parent, spec, set(indices), review_slots=shared)
    body_selection=spec.get('bodyMethodIndices')
    if body_selection is not None and (not isinstance(body_selection,list)or len(body_selection)>32768 or any(type(i)is not int or i not in ids for i in body_selection)or len(set(body_selection))!=len(body_selection)):
        raise ValueError('Body selection must contain distinct selected source method IDs')
    if body_selection is not None:
        body_selection=set(body_selection)
    surfaces={}
    surface_rows=spec.get('externalMethodSurfaces',[])
    if not isinstance(surface_rows,list)or len(surface_rows)>64:raise ValueError('At most 64 explicit platform surfaces required')
    for item in surface_rows:
        if not isinstance(item,dict)or set(item)!={'typeIndex','methods','purpose','evidence'}or type(item['typeIndex'])is not int:raise ValueError('Invalid platform surface identity')
        ti=item['typeIndex'];selected=item['methods']
        if ti not in indices or ti in spec['typeIndices']or ti in surfaces or md['types'][ti]['fieldCount']or item.get('purpose')!='platform-basic':raise ValueError('Platform surface must be an explicit fieldless dependency, not a root owner')
        if not isinstance(selected,list)or not selected or len(selected)>1024 or any(type(i)is not int for i in selected)or len(selected)!=len(set(selected)):raise ValueError('Distinct bounded platform surface methods required')
        for i in selected:
            if type(i)is not int or not 0<=i<len(md['methods'])or md['methods'][i]['declaringType']!=ti or md['methods'][i]['flags']&0x17!=0x16:raise ValueError('Platform surface requires original public static members')
        pin=item['evidence'];evidence=pinned(safe(manifest.parent/pin['path']),pin['sha256'])
        if not evidence or len(evidence)>1024**2:raise ValueError('Bounded nonempty platform boundary evidence required')
        surfaces[ti]=set(selected)
    dump = decode_dump(pinned(safe(manifest.parent/spec['dump']['path']), spec['dump']['sha256']))
    blocks = {int(m[2]): (block.splitlines()[0], m[1], block) for block in re.split(r'^// Namespace: ', dump, flags=re.M)[1:] if (m := re.search(r'^(.*) // TypeDefIndex: (\d+)$', block, re.M))}
    out = new_output(args.output, [manifest])
    matched = {}
    blocked = []
    capture_owners=set()
    capture_methods=set()
    allowed_captures=receiver_owners
    if receiver_owners is None:receiver_owners=frozenset(indices)
    selected_ids=set(ids)
    pending=[] if declarations_only else [ids[start:start+1024] for start in range(0,len(ids),1024)]
    for number, methods in enumerate(pending,1):
        batch = dict(spec, profile='instance-state-v1', methods=methods)
        batch.pop('typeIndices', None)
        batch['stateBindings'] = [r for r in spec.get('stateBindings', []) if r['metadataMethodIndex'] in batch['methods']]
        # Keep original manifest base for source pins; state producer receives the
        # explicit batch spec directly and never changes or installs the project.
        result = prepare_state(SimpleNamespace(manifest=str(manifest), output=str(out/f'fragments-{number}')), batch,receiver_owners=receiver_owners)
        report = json.loads(Path(result['report']).read_text())
        matched.update({r['metadataMethodIndex']: r for r in report['methods']})
        blocked += report['blockedMethods']
        dependencies=set()
        for method in report['methods']:
            if body_selection is None or method['metadataMethodIndex'] in body_selection:
                dependencies.update(capture_dependencies(md,method,allowed_captures))
        additional=sorted(dependencies-selected_ids)
        if additional:
            capture_methods.update(additional)
            capture_owners.update(md['methods'][i]['declaringType'] for i in additional)
            if len(ids)+len(capture_methods)>32768 or len(set(indices)|capture_owners)>1024:
                raise ValueError('Generated capture dependencies exceed owner budget')
            selected_ids.update(additional)
            if body_selection is not None:
                body_selection.update(additional)
            pending.extend(additional[start:start+1024] for start in range(0,len(additional),1024))
    if capture_owners:
        indices=[*indices,*sorted(capture_owners-set(indices))]
        declarations,_=source_declarations(md,dump,spec,set(indices))
    from grea.recovery.code.wasm.owner_declarations import method_rows, property_contracts, constraints
    reviewed = {}
    member_edits = {}
    superseded_reviews = []
    addresses = review_addresses(declarations) if reviews else {}
    for review in reviews:
        index = review['metadataMethodIndex']
        if type(index) is not int or index not in ids or (body_selection is not None and index not in body_selection):
            raise ValueError('Review must address a selected source method body')
        if resolve_review(review, md, dump, addresses, functions, shared) is None:
            raise ValueError('Reviewed method lacks addressed source declaration')
        reviewed_source, evidence = review_text(manifest.parent, review)
        edit = read_member_edit(manifest.parent, review, md, reviewed_source, evidence)
        # Only complete recovery rows are matched. Partial bodies stay in blockedMethods.
        if index in matched:
            superseded_reviews.append(dict(
                metadataMethodIndex=index,
                reviewedBodySha256=review['body']['sha256'],
                generatedBodySha256=hashlib.sha256(matched[index]['source'].encode('utf-8')).hexdigest(),
            ))
        else:
            reviewed[index] = reviewed_source
            if edit is not None:
                member_edits[index] = edit
    inline_reviews = {i: body for i, body in reviewed.items()
                      if i not in member_edits or member_edits[i]["initializerOnly"]}
    compatibility = {}
    compatibility_sources = spec.get('compatibilitySources', [])
    if not isinstance(compatibility_sources, list) or len(compatibility_sources) > len(indices):
        raise ValueError('Bounded serialization compatibility sources required')
    for item in compatibility_sources:
        ti = item['typeIndex']
        if ti not in indices or ti in compatibility:
            raise ValueError('Distinct selected serialization compatibility owners required')
        previous_path = safe(manifest.parent/item['path'])
        if previous_path.stat().st_size > 8*1024**2:
            raise ValueError('Serialization compatibility source budget exceeded')
        previous = pinned(previous_path, item['sha256'])
        from grea.recovery.code.wasm.method_type_owners import ordinary_types
        if md['qualifiedNames'][ti] not in ordinary_types(previous):
            raise ValueError('Serialization compatibility source owner differs')
        fields = re.findall(r'\[(?:UnityEngine\.)?SerializeField\]\s*(?:private|public|internal|protected)\s+([^;{}]+?)\s+(\w+)\s*;', previous.decode('utf-8-sig'))
        compatibility[ti] = fields
    imports=spec.get('usingNamespaces',[])
    if not isinstance(imports,list) or len(imports)>64 or len(set(imports))!=len(imports) or any(not isinstance(n,str)or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',n)for n in imports):raise ValueError('Bounded namespace imports required')
    owner_imports={}
    import_rows=spec.get('ownerImports',[])
    if not isinstance(import_rows,list)or len(import_rows)>len(indices):raise ValueError('Bounded owner namespace imports required')
    for item in import_rows:
        ti=item['typeIndex'];ns=item['namespaces']
        if ti not in indices or ti in owner_imports or not isinstance(ns,list)or len(ns)>64 or len(ns)!=len(set(ns)) or any(not isinstance(n,str)or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',n)for n in ns):raise ValueError('Distinct selected owner namespace imports required')
        owner_imports[ti]=ns
    if closure is not None:
        for edge in closure['edges']:
            ns=md['types'][edge['toTypeIndex']]['namespace']
            if ns and re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',ns):
                dest=owner_imports.setdefault(edge['fromTypeIndex'],[])
                if ns not in dest:dest.append(ns)
    from grea.recovery.code.wasm.owner_lowering import capture_header, generated_type_map, replace_generated_types, unavailable_base_initializers
    generated_types=generated_type_map(md)
    owners = []
    from .wasm_runtime_delegates import prove as prove_delegate, source_calls
    delegate_slots = {md['types'][ti]['methodStart']+n:slot for (_,ti,_),(slot,n) in declarations.items()}
    delegate_lookup = source_calls(functions)
    from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver
    image=DataImage()
    for segment in spec['segments']:image.add(pinned(safe(manifest.parent/segment['path']),segment['sha256']))
    from grea.recovery.code.wasm.wasm_memory_image import enable_initial_memory
    enable_initial_memory(image,manifest.parent,spec)
    type_resolver=Resolver(image,md,spec['metadataRegistrationAddress'],md_raw,cache_types=True)
    for ti in indices:
        t = md['types'][ti]
        namespace, header, block = blocks[ti]
        rows = method_rows(md,t,block)
        folder = out/'owners'/str(ti)
        folder.mkdir(parents=True)
        (folder/'source.txt').write_text(block, newline="\n")
        entry = dict(type=md['qualifiedNames'][ti], typeIndex=ti, sourceMethods=len(rows), declaredMethods=rows, matchedMethods=sum(r['metadataMethodIndex'] in matched for r in rows), reviewedMethods=sum(r['metadataMethodIndex'] in reviewed for r in rows), originalDeclaration=str((folder/'source.txt').relative_to(out)), generatedTypeNames={n:v for n,v in generated_types.items()if n in block or n.rsplit('.',2)[-2:]==md['qualifiedNames'][ti].rsplit('.',2)[-2:]}, native='not_run', adoptable=False)
        # Blocked methods with a single root cause render their partial body (explicit throwing gaps)
        # instead of a bare stub; they stay blocked and are never counted as recovered.
        partial = {b['metadataMethodIndex']: a['partialBody']['source'] for b in blocked for a in b.get('attempts') or [] if a.get('partialBody')}
        bodies = partial | {i: r['source'] for i, r in matched.items()} | inline_reviews
        if body_selection is not None:
            bodies={i:body for i,body in bodies.items()if i in body_selection}
            entry['emittedBodyMethodIndices']=sorted(i for i in bodies if md['methods'][i]['declaringType']==ti)
        if ti in surfaces:
            entry['platformSurface']=dict(methods=sorted(surfaces[ti]),sourceRestored=False,omittedMethods=[r['metadataMethodIndex']for r in rows if r['metadataMethodIndex']not in surfaces[ti]])
            rows=[r for r in rows if r['metadataMethodIndex']in surfaces[ti]]
            bodies={i:'throw new System.PlatformNotSupportedException("GREA platform service is outside the approved basic implementation");'for i in surfaces[ti]}
        try:
            nested=t['declaringIl2CppTypeIndex']>=0
            render_header=header
            from grea.recovery.code.wasm.iterator_owners import is_iterator_name
            iterator_owner=is_iterator_name(t['name'])
            if nested:
                if not iterator_owner and not re.fullmatch(r'[A-Za-z_]\w*(?:`\d+)?',t['name']) and md['qualifiedNames'][ti]not in generated_types:raise ValueError('Generated nested owner requires separate lowering')
                parent=next((x for x in md['types']if x['byvalTypeIndex']==t['declaringIl2CppTypeIndex']),None)
                if not parent:raise ValueError('Nested owner parent identity unavailable')
                entry['declaringTypeIndex']=parent['index']
                local=generated_types.get(md['qualifiedNames'][ti],re.sub(r'`\d+','',t['name'])).rsplit('.',1)[-1]
                if md['qualifiedNames'][ti] in generated_types:
                    render_header=capture_header(header,t['name'],local)
                else:
                    render_header=re.sub(r'((?:class|struct|enum) )[^ :<]+(?:<>c__DisplayClass\w*)?',lambda m:m[1]+local,header,count=1)
            parameters,clauses=constraints(md_raw,t,resolve_type=lambda i:type_resolver.registered_type(i)['name'])
            type_names=None if iterator_owner else re.search(r' (?:class|struct|interface) [^< :]+<([^<>]+)>',render_header)
            if [p['name']for p in parameters] != ([x.strip()for x in type_names[1].split(',')]if type_names else []):
                raise ValueError('Generic owner parameter identity differs')
            method_clauses={}
            for row in rows:
                m=md['methods'][row['metadataMethodIndex']];pars,clause=constraints(md_raw,m,method=True,resolve_type=lambda i:type_resolver.registered_type(i)['name'])
                if pars:
                    names=re.search(r' [^ ()]+<([^<>]+)>\(',row['signature'])
                    if not names or [p['name']for p in pars]!=[n.strip()for n in names[1].split(',')]:raise ValueError('Generic method parameter identity differs')
                method_clauses[m['index']]=clause
            props=property_contracts(md_raw,t,entry['declaredMethods'],explicit_names=('System.Collections.Generic.IEnumerator<System.Object>.Current','System.Collections.IEnumerator.Current') if iterator_owner else ())
            from grea.recovery.code.wasm.owner_declarations import event_contracts
            events=event_contracts(md_raw,t,entry['declaredMethods'])
            if ti in surfaces:
                props={n:p for n,p in props.items()if set(p['accessors'].values())<=surfaces[ti]}
                events={n:e for n,e in events.items()if set(e['accessors'].values())<=surfaces[ti]}
            from grea.recovery.code.wasm.owner_declarations import delegate_source
            delegate=delegate_source(md,t,render_header,rows,raw=md_raw,resolve_type=lambda i:replace_generated_types(type_resolver.registered_type(i)['name'],generated_types))
            from grea.recovery.code.wasm.iterator_owners import render as render_iterator
            iterator=render_iterator(md,md_raw,t,header,block,rows,bodies,lambda i:replace_generated_types(type_resolver.registered_type(i)['name'],generated_types)) if iterator_owner else None
            if iterator is not None:
                code,missing,mappings=iterator;entry['iteratorMethodMappings']=mappings;entry['nativeIteratorType']='GreaSourceType'+str(ti)
            elif re.fullmatch(r'(?:public|internal|private|protected) enum [A-Za-z_]\w*',render_header):
                from grea.recovery.code.wasm.owner_declarations import enum_members
                underlying,values=enum_members(md,t,header.split(' enum ',1)[1],block)
                code=('namespace '+namespace+' {\n'if namespace and not nested else '')+render_header+' : '+underlying+' { '+', '.join(n+' = '+v for n,v in values)+' }\n'+('}\n'if namespace and not nested else '');missing=[];entry['sourceEnum']=dict(underlying=underlying,values=values)
            elif delegate is not None:
                entry['usingNamespaces']=list(dict.fromkeys(imports+owner_imports.get(ti,[])))
                code=delegate if nested else ''.join('using '+n+';\n'for n in ['System',*entry['usingNamespaces']])+('namespace '+namespace+' {\n'if namespace else '')+delegate+('}\n'if namespace else '')
                missing=[];entry['runtimeDelegate']=True
                indices_here = {r['metadataMethodIndex'] for r in rows}
                if not declarations_only and (body_selection is None or indices_here<=body_selection) and not indices_here & reviewed.keys():
                    proofs=prove_delegate(type_resolver,t,rows,delegate,delegate_slots,functions,delegate_lookup)
                    covered=[r for r in proofs if r['metadataMethodIndex'] not in matched]
                    if covered:
                        entry['runtimeDelegateMethods']=covered
            else:
                render_block,render_rows=block,rows
                if re.search(r'\bObject\b',block):
                    if type_resolver is None:
                        from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver
                        image=DataImage()
                        for segment in spec['segments']:image.add(pinned(safe(manifest.parent/segment['path']),segment['sha256']))
                        from grea.recovery.code.wasm.wasm_memory_image import enable_initial_memory
                        enable_initial_memory(image,manifest.parent,spec)
                        type_resolver=Resolver(image,md,spec['metadataRegistrationAddress'],md_raw)
                    from grea.recovery.code.wasm.owner_declarations import qualify_object_types
                    render_block,render_rows,entry['qualifiedObjectTypes']=qualify_object_types(md_raw,md,t,block,rows,lambda i:type_resolver.registered_type(i)['name'])
                entry['managedExternCandidates']=[r['metadataMethodIndex']for r in rows if 'extern'in r['signature'].split('(',1)[0].split()]
                if type_resolver is None:
                    from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver
                    image=DataImage()
                    for segment in spec['segments']:image.add(pinned(safe(manifest.parent/segment['path']),segment['sha256']))
                    from grea.recovery.code.wasm.wasm_memory_image import enable_initial_memory
                    enable_initial_memory(image,manifest.parent,spec)
                    type_resolver=Resolver(image,md,spec['metadataRegistrationAddress'],md_raw)
                from grea.recovery.code.wasm.owner_declarations import qualify_named_types
                render_header,render_block,render_rows,entry['qualifiedTypes'],entry['qualificationGaps']=qualify_named_types(md_raw,md,t,render_header,render_block,render_rows,lambda i:type_resolver.registered_type(i)['name'])
                entry['usingNamespaces']=list(dict.fromkeys(imports+owner_imports.get(ti,[])))
                generated_names={r['metadataMethodIndex']:(md['methods'][r['metadataMethodIndex']]['name'],'GreaSourceMethod'+str(r['metadataMethodIndex']))for r in rows if md['methods'][r['metadataMethodIndex']]['name'].startswith('<')}
                entry['generatedMethodNames']=[dict(metadataMethodIndex=i,sourceName=n[0],nativeName=n[1],sourceVisibility=md['methods'][i]['flags']&7,candidateVisibility=generated_visibility(n[0],md['methods'][i]['flags']&7),behaviorVerified=False)for i,n in generated_names.items()]
                render_header=replace_generated_types(render_header,generated_types)
                render_block=replace_generated_types(render_block,generated_types)
                # Captured owner/locals keep raw FieldDef identities in display classes.
                for f in md['fields'][t['fieldStart']:t['fieldStart']+t['fieldCount']]:
                    native=generated_field_name(f['name'],f['index'])
                    if native!=f['name']:
                        render_block=re.sub(r'(?<![\w])'+re.escape(f['name'])+r'(?=; // 0x)',native,render_block)
                render_rows=[dict(r,signature=replace_generated_types(r['signature'],generated_types))for r in render_rows]
                entry['omittedPartialConstructors']=[]
                entry['unloweredConstructors']=[]
                proven={i:r['baseConstructor']['initializer']for i,r in matched.items()if i in bodies and md['methods'][i]['declaringType']==ti and r.get('baseConstructor',{}).get('initializer')}
                initializers=unavailable_base_initializers(md,t,rows,blocks,bodies,lambda i:type_resolver.registered_type(i),partial_methods=partial.keys()-matched.keys()-inline_reviews.keys(),omitted=entry['omittedPartialConstructors'],proven=proven,unlowered_methods=matched.keys()-inline_reviews.keys(),unlowered=entry['unloweredConstructors'])
                for i in proven:bodies[i]=matched[i]['constructorBody']
                entry['sourceBaseInitializers']={i:matched[i]['baseConstructor']for i in proven}
                if body_selection is not None:entry['emittedBodyMethodIndices']=sorted(i for i in bodies if md['methods'][i]['declaringType']==ti)
                entry['unavailableBaseInitializers']={i:v for i,v in initializers.items()if i not in proven}
                field_initializers={}
                constructors=[r['metadataMethodIndex']for r in rows if md['methods'][r['metadataMethodIndex']]['name']=='.ctor']
                initialized=[i for i in constructors if i in bodies and matched.get(i,{}).get('fieldInitializers')]
                if initialized:
                    if len(constructors)!=1:raise ValueError('Shared field initializers require a unique original constructor')
                    ci=initialized[0];field_initializers={v['name']:v if {'typeInitialization','componentInitialization','valueInitialization'}&v.keys() else v['expression'] for v in matched[ci]['fieldInitializers']};bodies[ci]=matched[ci].get('constructorBody','')
                entry['sourceFieldInitializers']=field_initializers
                from grea.recovery.code.wasm.explicit_interfaces import methods as explicit_interface_methods
                explicit=explicit_interface_methods(md_raw,md,t,render_rows,type_resolver)
                entry['explicitInterfaceMethods']=explicit
                guards={i:matched[i]['source'] for i in proven if matched[i]['baseConstructor'].get('classInitialization')}
                code, missing = render_owner(render_header, ''if nested else namespace, render_block, render_rows, bodies,properties=props,events=events,type_constraints=clauses,method_constraints=method_clauses,nested=nested,using_namespaces=entry['usingNamespaces'],generated_names=generated_names,constructor_initializers=initializers,field_initializers=field_initializers,explicit_methods=explicit,constructor_guards=guards)
                if nested:
                    start=code.index(render_header)
                    if code[:start].rstrip().endswith('[Serializable]'):start=code.rfind('[Serializable]',0,start)
                    code=code[start:]
            if nested:entry['memberFragment']=True
            entry['abstractDeclarations']=sum(r['abstract'] for r in rows)
            entry['sourceProperties']=props
            entry['sourceEvents']=events
            retained = []
            for spelling, field in compatibility.get(ti, []):
                from grea.recovery.code.wasm.source_signatures import type_spelling_matches
                pattern = r'(?m)^    (?:\[(?:UnityEngine\.)?SerializeField\] )?((?:private|public|internal|protected) ([^;]+?) ' + re.escape(field) + r';)$'
                match = re.search(pattern, code)
                if not match or not (type_spelling_matches(spelling, match[2]) or type_spelling_matches(match[2], spelling)):
                    raise ValueError('Serialized compatibility field missing or changed: ' + field)
                if '[SerializeField]'not in match[0]and '[UnityEngine.SerializeField]'not in match[0]:
                    code = re.sub(pattern, r'    [UnityEngine.SerializeField] \1', code, count=1)
                retained.append(field)
            entry['retainedSerializedFields'] = retained
            path = folder/(t['name']+'.cs.txt')
            path.write_text(code, newline="\n")
            entry.update(candidate=str(path.relative_to(out)), candidateSha256=hashlib.sha256(path.read_bytes()).hexdigest(), missingMethods=missing, allBodiesPresent=not missing and not entry.get('runtimeDelegate',False))
            if ti in surfaces or declarations_only:entry['allBodiesPresent']=False
        except ValueError as error:
            entry['renderBlocked'] = str(error)
        owners.append(entry)
    from .wasm_receiver_bodies import collect, insert
    projections=collect([*matched.values(), *blocked], reviewed=reviewed)
    for entry in owners:
        ti=entry['typeIndex']
        if ti not in projections:continue
        if not entry.get('candidate') or entry.get('memberFragment'):
            raise ValueError('Receiver-independent method needs its declaring owner candidate')
        path=out/entry['candidate']
        content=insert(path.read_text(),entry['type'],projections[ti]).encode()
        path.write_bytes(content)
        entry['candidateSha256']=hashlib.sha256(content).hexdigest()
    embed_nested_candidates(out,owners,{i:block[0]for i,block in blocks.items()})
    apply_member_edits(out, owners, md, member_edits)
    report = dict(schemaVersion=1, source={k:spec[k] for k in ('metadata','dump','segments')}, compatibilitySources=spec.get('compatibilitySources', []), owners=owners, matchedMethods=list(matched.values()), reviewedMethodIds=sorted(reviewed), blockedMethods=blocked, native='not_run', projectChanged=False, limitations=['Candidate text only; no Unity writes or automatic adoption.', 'Unmatched renderable methods explicitly throw; unsupported owner syntax remains original evidence. Neither is recovered behavior.', 'Original base/dependency types are preserved, not substituted. Compilation, serialization compatibility and independent behavior must be verified before adoption.'])
    report['supersededReviews'] = superseded_reviews
    if declarations_only:report['declarationsOnly']=True
    if capture_methods:report['embeddedCaptureMethods']=sorted(capture_methods)
    if closure is not None:
        write_json(out/'declaration-closure.json',closure);report['declarationClosure']='declaration-closure.json'
    write_json(out/'owner-candidates.json', report)
    return dict(status='prepared', sourceOwners=len(owners), sourceMethods=len(ids), matchedMethods=len(matched), reviewedMethods=len(reviewed), supersededReviewedMethods=len(superseded_reviews), supersededReviews=superseded_reviews, renderedOwners=sum('candidate' in r and not r.get('memberFragment') for r in owners), nestedMemberCandidates=sum(r.get('memberFragment',False)and 'candidate'in r for r in owners), ownersWithAllBodies=sum(r.get('allBodiesPresent', False) for r in owners), report=str(out/'owner-candidates.json'), native='not_run', projectChanged=False)


def embed_nested_candidates(out, owners, namespaces):
    """Compose deepest members first; request order never changes the result."""
    by_owner={o['typeIndex']:o for o in owners}
    def depth(entry):
        seen=set();n=0
        while entry.get('memberFragment'):
            ti=entry['typeIndex']
            if ti in seen:raise ValueError('Cyclic source nesting')
            seen.add(ti);n+=1;entry=by_owner.get(entry['declaringTypeIndex'],{})
        return n
    for entry in sorted(owners,key=depth,reverse=True):
        if not entry.get('memberFragment') or 'candidate'not in entry:continue
        parent=by_owner.get(entry['declaringTypeIndex'])
        if not parent or 'candidate'not in parent:continue
        path=out/parent['candidate'];code=path.read_text();pos=code.rfind('}')
        if namespaces.get(parent['typeIndex'])and not parent.get('memberFragment'):pos=code.rfind('}',0,pos)
        if pos<0:raise ValueError('Parent candidate lacks source body boundary')
        code=code[:pos]+(out/entry['candidate']).read_text()+'\n'+code[pos:];path.write_text(code, newline="\n")
        # Nested declarations share their parent's compilation unit. Preserve
        # their source-bound imports when stripping the standalone fragment.
        inherited=[n for n in entry.get('usingNamespaces',[])if n not in parent.get('usingNamespaces',[])]
        parent.setdefault('usingNamespaces',[]).extend(inherited)
        if not parent.get('memberFragment'):
            code=''.join('using '+n+';\n'for n in inherited)+code;path.write_text(code, newline="\n")
        parent['candidateSha256']=hashlib.sha256(path.read_bytes()).hexdigest();parent.setdefault('embeddedTypeIndices',[]).append(entry['typeIndex'])
        parent['allBodiesPresent']=parent['allBodiesPresent']and (entry['allBodiesPresent']or entry.get('runtimeDelegate',False))
        entry['embeddedIn']=parent['candidate']
