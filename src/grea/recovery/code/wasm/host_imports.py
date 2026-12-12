"""Bind exact IL2CPP imports to original JavaScript and emit verified Unity host consumers."""
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from grea.host.provider_tools import acorn_file, node_executable
from grea.kernel.io import encoded, new_output, safe, sha, write_json
from grea.recovery.code.wasm.corpus_replay import file_pin, read_spec
from grea.recovery.code.wasm.unity_method_overlay import decode_dump, function_table, pinned, source_declarations
from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29, _scan_wasm
from grea.recovery.code.wasm.wasm_record_structures import instructions

HERE = Path(__file__).parent
WORD = r'[A-Za-z_$][\w$]*'
HELPERS = {'stringToUtf8': [127], 'utf8ToString': [127], 'freeUtf8': [], 'delegateToPointer': [127]}


def shape(ops, imported, helpers, signature, delegates):
    """Whitelist complete wrappers, including the marshal/free and bool conversion instructions."""
    index = imported['functionIndex']
    call = (0x10, index)
    head, _, tail = signature.partition('(')
    if 'extern' not in head.split() or 'static' not in head.split():
        raise ValueError('Expected a static extern declaration')
    params = tail.partition(')')[0].strip()
    result = head.split()[-2]
    if result in ('string', 'System.String') and imported['signature'] == {'params': [127, 127], 'results': [127]}:
        arguments = [re.fullmatch(r'(?:string|System\.String)(?:\s+(@?[A-Za-z_]\w*))?', p.strip())
                     for p in params.split(',')]
        if len(arguments) == 2 and all(arguments):
            get, put, invoke = 0x20, 0x21, 0x10
            encode, decode, free = (helpers.get(role) for role in ('stringToUtf8', 'utf8ToString', 'freeUtf8'))
            if len({encode, decode, free}) == 3 and ops == [(get, 0), (invoke, encode), (put, 0), (get, 1), (invoke, encode), (put, 1),
                       (get, 0), (get, 1), call, (put, 2), (get, 2), (invoke, decode), (put, 3),
                       (get, 2), (invoke, free), (get, 0), (invoke, free), (get, 1), (invoke, free),
                       (get, 3), (0x0f,), (0x0b,)]:
                return 'StringPair', [(a[1] or f'greaArg{i}').lstrip('@') for i, a in enumerate(arguments)]
    if (ops == [call, (0x0f,), (0x0b,)] and result == 'int' and not params
            and imported['signature'] == {'params': [], 'results': [127]}):
        return 'Int32', None
    if ops == [call, (0x41, 0), (0x47,), (0x0f,), (0x0b,)]:
        if (result, params, imported['signature']) == ('bool', '', {'params': [], 'results': [127]}):
            return 'Flag', None
    elif imported['signature'] == {'params': [127], 'results': []} and result == 'void':
        match = re.fullmatch(r'([\w.]+)(?:\s+(@?[A-Za-z_]\w*))?', params)
        if match:
            typ, param = match[1], (match[2] or 'greaArg0').lstrip('@')
            get = (0x20, 0)
            if typ in ('string', 'System.String') and ops == [
                    get, (0x10, helpers.get('stringToUtf8')), (0x21, 0), get, call,
                    get, (0x10, helpers.get('freeUtf8')), (0x0b,)]:
                return 'Text', param
            if typ in delegates and ops == [get, (0x10, helpers.get('delegateToPointer')), call, (0x0b,)]:
                return 'Register', param
    raise ValueError('Unsupported managed declaration, marshalling or WASM import instruction sequence')


def bindings(source_dir, report, spec):
    source = report['source']
    def source_bytes(pin):
        return pinned(safe(source_dir / file_pin(pin)['path']), pin['sha256'])
    md = _metadata_v29(source_bytes(source['metadata']))
    dump = decode_dump(source_bytes(source['dump']))
    ids = spec['methods']
    if not isinstance(ids, list) or not 1 <= len(ids) <= 256 or any(
            type(i) is not int or not 0 <= i < len(md['methods']) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('Expected distinct, bounded metadata method indices')
    types = {md['methods'][i]['declaringType'] for i in ids}
    declared, _ = source_declarations(md, dump, source, types)
    by_id = {md['types'][key[1]]['methodStart'] + ordinal: (key, slot)
             for key, (slot, ordinal) in declared.items()}
    delegates = set(re.findall(r'^.*?\bclass ([\w.]+) : (?:System\.)?MulticastDelegate // TypeDefIndex:', dump, re.M))
    rows = {r['metadataMethodIndex']: r for r in report['blockedMethods']}
    scopes, segments = {}, {}
    platform = spec['target'].get('platform')
    strings = platform == 'unity-host-string-queries'
    contract_only = platform == 'source-import-contract'
    checked_slots = strings or platform == 'unity-required-host-calls' or contract_only
    table_sources, imported_tables, type_signatures = {}, {}, {}
    helper_pins = spec.get('marshalHelpers', [])
    if not isinstance(helper_pins, list) or len(helper_pins) > 256:
        raise ValueError('Invalid reviewed marshal helper list')
    for pin in source['segments']:
        raw = source_bytes(pin)
        imports = {}
        segment = pin['sha256']
        bindings = dict(tables=[], globals=[]) if checked_slots else None
        types_for_segment = {} if checked_slots else None
        bodies = {b['functionIndex']: b for b in _scan_wasm(raw, function_imports=imports,
                  binding_imports=bindings,type_signatures=types_for_segment)[0]}
        if checked_slots:
            imported_tables[segment] = bindings
            type_signatures[segment] = types_for_segment
        roles = {}
        for item in helper_pins:
            if item['segmentSha256'] != pin['sha256']:
                continue
            role = item['role']
            idx = item['functionIndex']
            b = bodies.get(idx)
            if (role not in HELPERS or role in roles or not b or b['sha256'] != item['sha256'] or
                    b['typeSignature'] != {'params': [127], 'results': HELPERS[role]}):
                raise ValueError('Marshal helper bytes, identity or signature differ')
            roles[role] = idx
        segments[pin['sha256']] = raw, bodies, imports, roles
        for slot, idx in function_table(raw).items():
            scopes[slot] = pin['sha256'], idx
            if checked_slots:
                table_sources.setdefault(slot, []).append((segment,idx))
    if any(i['segmentSha256'] not in segments for i in helper_pins):
        raise ValueError('Unknown marshal helper segment')
    selected = []
    for i in sorted(ids):
        if i not in rows or i not in by_id:
            raise ValueError(f'Missing external fragment or addressed declaration: {i}')
        row = rows[i]
        (owner, _, signature), slot = by_id[i]
        seg, idx = scopes[slot]
        raw, bodies, imports, roles = segments[seg]
        b = bodies[idx]
        proof = row.get('externalCalls', {})
        direct = proof.get('directImports', [])
        if (owner != row['type'] or proof.get('slot') != slot or proof.get('wrapperFunctionIndex') != idx
                or row['sourceBody'] != dict(sha256=b['sha256'], segmentSha256=seg, bytes=b['bytes'])
                or len(direct) != 1):
            raise ValueError(f'External wrapper evidence differs: {i}')
        imp = imports.get(direct[0]['functionIndex'])
        if not imp or any(direct[0].get(k) != v for k, v in imp.items()):
            raise ValueError(f'Import evidence differs: {i}')
        code = raw[b['offset']:b['offset'] + b['bytes']]
        ops, local_types = instructions(code, state_constants=True, typed_locals=True, object_abi=True)
        if checked_slots:
            from .wasm_shared_events import split_forwarder, table_binding
            shadowed = []
            for earlier, function in table_sources[slot][:-1]:
                earlier_raw, earlier_bodies, earlier_imports, _ = segments[earlier]
                stub = earlier_bodies.get(function)
                if not stub or stub['typeSignature'] != b['typeSignature']:
                    raise ValueError('Shadowed host slot has a different ABI')
                table_binding(imported_tables[earlier],imported_tables[seg])
                start = stub['offset']
                proof = split_forwarder(earlier_raw[start:start+stub['bytes']],stub['typeSignature'],earlier_imports,
                                        imported_tables[earlier],type_signatures[earlier])
                shadowed.append(dict(segmentSha256=earlier,functionIndex=function,sha256=stub['sha256'],binding=proof))
        if strings:
            from .host_string_queries import return_wrapper
            param = return_wrapper(ops,local_types,b['typeSignature'],imp,signature,seg,segments,
                                   table_sources,imported_tables,type_signatures[seg])
            operation = 'StringQuery'
        elif platform in ('unity-optional-host-calls', 'unity-required-host-calls'):
            from .host_optional_calls import wrapper
            param = wrapper(ops,local_types,b['typeSignature'],imp,roles,signature,
                            values=platform == 'unity-optional-host-calls')
            operation = 'RequiredHostCall' if platform == 'unity-required-host-calls' else 'OptionalHostCall'
        elif contract_only:
            try:
                operation, param = shape(ops, imp, roles, signature, delegates)
            except ValueError:
                from .host_optional_calls import wrapper
                param = wrapper(ops,local_types,b['typeSignature'],imp,roles,signature,buffer_contract=True)
                operation = 'HostCall'
        else:
            operation, param = shape(ops, imp, roles, signature, delegates)
        if checked_slots and shadowed and not contract_only:
            param['splitForwarders'] = shadowed
        # IL2CPP can append an unused MethodInfo* argument to a managed wrapper.
        abi = imp['signature']
        method = md['methods'][i]
        if (method['flags'] & 0x2010 != 0x2010 or method['name'] != signature.partition('(')[0].split()[-1]
                or method['parameterCount'] != len(abi['params']) or
                direct[0].get('instruction') != ops.index((0x10, imp['functionIndex']))):
            raise ValueError('Managed metadata or call instruction differs')
        if b['typeSignature'] not in (abi, dict(params=[*abi['params'], 127], results=abi['results'])):
            raise ValueError('Wrapper and import ABI differ')
        selected.append(dict(metadataMethodIndex=i, owner=owner, signature=signature, slot=slot, wrapperIndex=idx,
                             bodySha256=b['sha256'], moduleSha256=seg, operation=operation, parameter=param,
                             module=imp['module'], name=imp['name'], importIndex=imp['functionIndex'],
                             **({'splitForwarders':shadowed} if contract_only and shadowed else {})))
    return selected


def target_source(spec):
    aliases, properties = spec['globalAliases'], spec.get('properties', {})
    reserved = {'Module','globalThis','UTF8ToString','Pointer_stringify','setTimeout','clearTimeout',
                'Object','Map','Date','Number','String','JSON','Array','Error','Reflect','TypeError'}
    def valid(k):
        return isinstance(k, str) and re.fullmatch(WORD, k, re.ASCII) and k not in reserved and not k.startswith('__')
    if (spec.get('platform') != 'macos-mono' or not isinstance(aliases, list) or not 1 <= len(aliases) <= 8
            or not all(valid(k) for k in aliases) or len(set(aliases)) != len(aliases)
            or not isinstance(properties, dict) or len(properties) > 64
            or any(not valid(k) or k in aliases or type(v) not in (bool, str, int, type(None))
                   for k, v in properties.items())):
        raise ValueError('Unsupported macOS host environment')
    values = [f'globalThis[{json.dumps(k)}]=globalThis;' for k in aliases]
    values.extend(f'globalThis[{json.dumps(k)}]={json.dumps(v)};' for k, v in sorted(properties.items()))
    indirect = spec.get('indirectCalls', [])
    if (not isinstance(indirect, list) or len(indirect) > 5
            or any(not isinstance(v, str) or not re.fullmatch('vi{0,4}', v) for v in indirect)
            or len(set(indirect)) != len(indirect)):
        raise ValueError('Unsupported indirect callback ABI')
    for sig in sorted(indirect):
        values.append('globalThis.dynCall_' + sig + ' = (id,...args) => {if (args.length !== ' +
                      str(len(sig)-1) + ' || !Number.isInteger(id) || args.some(x => (x|0)!==x)) '
                      'throw TypeError("Invalid indirect callback ABI"); globalThis.__greaInvoke(id,...args);};')
    return '\n'.join(values) + '\n' + (HERE / 'host_target.js').read_text('utf-8')


def prepare(args):
    manifest = safe(args.manifest)
    spec = read_spec(manifest, args.expected_manifest)
    if spec.get('schemaVersion') != 1:
        raise ValueError('Unsupported host request version')
    paths = {k: safe(manifest.parent / file_pin(spec[k])['path']) for k in ('fragments', 'script')}
    report = read_spec(paths['fragments'], spec['fragments']['sha256'])
    js = paths['script']
    if js.stat().st_size > 32*1024**2:
        raise ValueError('Source JS exceeds 32 MiB')
    original = pinned(js, spec['script']['sha256'])
    source_dir = paths['fragments'].parent
    if 'sourceRequest' in spec:
        source_pin = file_pin(spec['sourceRequest'])
        paths['sourceRequest'] = safe(manifest.parent / source_pin['path'])
        original_request = read_spec(paths['sourceRequest'], source_pin['sha256'])
        if any(original_request[k] != report['source'][k] for k in ('metadata','dump','segments')):
            raise ValueError('Fragment source identities differ from the original request')
        source_dir = paths['sourceRequest'].parent
    selected = bindings(source_dir, report, spec)
    linkage = dict(spec['linkage'])
    target = spec['target']
    external = target.get('platform') == 'source-import-contract'
    integer_options = target.get('platform') == 'unity-integer-options'
    host_calls = target.get('platform') in ('unity-optional-host-calls', 'unity-required-host-calls')
    string_queries = target.get('platform') == 'unity-host-string-queries'
    portable = target.get('platform') == 'unity-callback-slots'
    geometry = target.get('platform') == 'unity-screen-geometry'
    if external:
        if set(target) != {'platform'} or set(linkage) != {'frameworkModule', 'importTable'}:
            raise ValueError('Expected the original framework module and WASM import table')
        linkage['projection'] = 'import-contract'
    elif any(row['operation'] == 'StringPair' for row in selected):
        raise ValueError('The UTF-8 string query requires an explicit target implementation')
    elif string_queries:
        from .host_string_queries import validate_linkage
        validate_linkage(target, linkage, WORD)
        linkage['projection'] = 'host-string-queries'
    elif host_calls:
        fields={'frameworkModule','importTable','receiver'}
        if any(p['type']=='string' for row in selected for p in row['parameter']['parameters']):
            fields.add('stringDecoder')
        if (set(target)!={'platform'} or set(linkage)!=fields or
                any(not isinstance(linkage[k],str) or not re.fullmatch(WORD+r'\.'+WORD,linkage[k],re.ASCII)
                    for k in fields-{'frameworkModule','importTable'})):
            raise ValueError('Expected a source receiver and the string decoder used by its wrappers')
        linkage['projection']=target['platform'].removeprefix('unity-')
    elif integer_options:
        if (set(target) != {'platform'} or set(linkage) != {'frameworkModule','importTable','optionsObject','initializerModule'}
                or not re.fullmatch(WORD+r'\.'+WORD, linkage['optionsObject'], re.ASCII)
                or any(row['operation']!='Int32' for row in selected)):
            raise ValueError('Expected direct Int32 imports and their original configuration object')
        linkage['projection'] = 'integer-options'
    elif geometry:
        if (set(target) != {'platform'} or set(linkage) != {'frameworkModule','importTable','screenInfo'}
                or not isinstance(linkage['screenInfo'], dict) or any(row['operation'] != 'Int32' for row in selected)):
            raise ValueError('Expected a direct Int32 query and its original screen information API')
        linkage['projection'] = 'screen-geometry'
    elif portable:
        if (set(target) != {'platform'} or set(linkage) != {'frameworkModule', 'importTable'} or
                any(row['operation'] != 'Register' for row in selected)):
            raise ValueError('Expected only delegate registrations and the original framework import table')
        linkage['projection'] = 'callback-slots'
    else:
        if any(row['operation'] == 'Int32' for row in selected):
            raise ValueError('No Int32 host adapter for this target')
        prefix = target_source(target)
        for k in ('sdkNamespace','sdkReceiver'):
            if not re.fullmatch(WORD + r'\.' + WORD, linkage[k], re.ASCII):
                raise ValueError('Expected a named source SDK global and member')
            if linkage[k].split('.')[0] not in spec['target']['globalAliases']:
                raise ValueError('Source global lacks explicit target alias')
        for k in ('frameworkHelpers','targetBindings'):
            if not isinstance(linkage[k], list) or len(linkage[k]) > 128 or not all(
                    isinstance(n,str) and re.fullmatch(WORD,n,re.ASCII) for n in linkage[k]):
                raise ValueError('Expected explicit bounded JS identifier list')
    imports = sorted({(r['module'],r['name']) for r in selected})
    if len({m+'.'+n for m,n in imports}) != len(imports):
        raise ValueError('Ambiguous import identifier')
    linkage['imports'] = [dict(module=m, name=n) for m,n in imports]
    if host_calls:
        contracts={}
        for row in selected:
            identity=row['module'],row['name']
            proof=row['parameter']
            signature=dict(parameters=[p['type'] for p in proof['parameters']],result=proof['result'])
            if contracts.setdefault(identity,signature)!=signature:
                raise ValueError('Incompatible managed declarations for the same host import')
        for entry in linkage['imports']:
            entry.update(contracts[entry['module'],entry['name']])
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        (stage/'source.js').write_bytes(original)
        write_json(stage/'link.json', linkage)
        env = {k:v for k,v in os.environ.items() if k not in ('NODE_OPTIONS','NODE_PATH')}
        result = subprocess.run([node_executable(), '--max-old-space-size=768', str(HERE/'host_imports.cjs'),
                                 str(stage/'source.js'), str(stage/'link.json'), str(stage/'host.js'), str(stage/'map.json')],
                                env=dict(env, GREA_ACORN_FILE=acorn_file()), capture_output=True, timeout=90)
        if result.returncode:
            raise ValueError('Cannot bind source JavaScript: ' + result.stderr.decode('utf-8','replace')[:2500])
        program = (stage/'host.js').read_bytes()
        mapping = json.loads((stage/'map.json').read_bytes())
    if mapping['sourceSha256'] != spec['script']['sha256']:
        raise ValueError('Projected source changed')
    out = new_output(args.output, [manifest, *paths.values()])
    def save(name, data):
        (out/name).write_bytes(data)
        return dict(path=name, sha256=sha(data))
    mapping.update(target=spec['target'], requestedBindings=linkage.get('targetBindings', []), methods=selected,
                   marshalHelpers=spec.get('marshalHelpers', []), source=report['source'],
                   fragmentsSha256=spec['fragments']['sha256'])
    evidence = save('host-linkage.json', encoded(mapping))
    if external:
        wrappers = save('source-wrappers.js', program)
        write_json(out/'import-contract.json', dict(schemaVersion=1, linkage=evidence, wrappers=wrappers,
                                                   targetImplemented=False))
        return dict(status='bound_source_import', methods=len(selected), imports=len(imports),
                    targetImplemented=False, report=str(out/'import-contract.json'))
    program_pin = save('host.js', program)
    supports, slots, target_assets = {}, {}, []
    if string_queries:
        from .host_string_queries import consumers
        cls,slots,support,web = consumers(mapping,program,save)
        supports[cls] = support
        target_assets.append(web)
    elif host_calls:
        from .host_optional_calls import consumers
        cls,slots,support,web=consumers(mapping,program,save)
        supports[cls]=support
        target_assets.append(web)
    elif integer_options:
        from .host_integer_options import consumers
        cls,slots,support,web=consumers(mapping,program,save)
        supports[cls]=support
        target_assets.append(web)
    elif geometry:
        for entry in mapping['imports']:
            statements = entry['managedEvaluation']
            cls = 'SourceScreenQuery' + sha(encoded(statements))[:24]
            if cls not in supports:
                body = '\n'.join('            '+line for line in statements)
                managed = ('namespace Grea.Recovery {\n    public static class '+cls+' {\n'
                           '        public static int Read() { return Evaluate(UnityEngine.Screen.height, UnityEngine.Screen.safeArea); }\n'
                           '        public static int Evaluate(int height, UnityEngine.Rect? area) {\n'+body+'\n        }\n    }\n}\n')
                supports[cls] = save(cls+'.cs', managed.encode('utf-8'))
            slots[entry['module'], entry['name']] = cls
    elif portable:
        for entry in mapping['imports']:
            field = entry['storage']
            identity = [mapping['sourceSha256'], field['definition'], field['property']]
            cls = 'SourceCallbackSlot' + sha(encoded(identity))[:24]
            if cls not in supports:
                managed = ('namespace Grea.Recovery {\n    public static class ' + cls + ' {\n'
                           '        public static System.Delegate Value { get; private set; }\n'
                           '        public static void Register(System.Delegate callback) { Value = callback; }\n'
                           '    }\n}\n')
                supports[cls] = save(cls+'.cs', managed.encode('utf-8'))
            slots[entry['module'], entry['name']] = cls
    else:
        code = (prefix + '\nglobalThis.__greaImports = ').encode() + program
        template = (HERE/'UnitySourceHost.cs.txt').read_text('utf-8')
        cls = 'SourceHost' + sha(template.encode() + code)[:20]
        managed = template.replace('SOURCE_HOST_CLASS', cls).replace('SOURCE_HOST_BYTES',base64.b64encode(code).decode())
        supports[cls] = save(cls+'.cs', managed.encode('utf-8'))
    reviews = []
    for row in selected:
        if host_calls:
            declaration=row['parameter']
            args=', '.join('@'+p['name'] for p in declaration['parameters'])
            ret='return ' if declaration['result'] in ('int','bool') else ''
            statement=ret+'global::Grea.Recovery.'+cls+'.'+slots[row['module'],row['name']]+'('+args+');'
        elif integer_options or string_queries:
            statement='return global::Grea.Recovery.'+cls+'.'+slots[row['module'],row['name']]+'();'
        elif geometry:
            cls = slots[row['module'], row['name']]
            statement = f'return global::Grea.Recovery.{cls}.Read();'
        elif portable:
            cls = slots[row['module'], row['name']]
            statement = f'global::Grea.Recovery.{cls}.Register(@{row["parameter"]});'
        else:
            key = json.dumps(row['module']+'.'+row['name'], ensure_ascii=True)
            param = ', @'+row['parameter'] if row['parameter'] else ''
            statement = f'global::Grea.Recovery.{cls}.{row["operation"]}({key}{param});'
            if row['operation'] == 'Flag':
                statement = 'return '+statement
        body = save(str(row['metadataMethodIndex'])+'.cs.txt', statement.encode('utf-8'))
        reviews.append(dict(metadataMethodIndex=row['metadataMethodIndex'],bodySha256=row['bodySha256'],
                            moduleSha256=row['moduleSha256'],body=body,evidence=[evidence,program_pin,supports[cls],*target_assets]))
    write_json(out/'host-reviews.json', dict(schemaVersion=1, reviewedMethods=reviews, supportSources=list(supports.values()),
                                           projection=program_pin, linkage=evidence, **(dict(targetAssets=target_assets) if target_assets else {})))
    return dict(status='source_host_candidate', methods=len(selected), imports=len(imports), target=spec['target']['platform'],
                report=str(out/'host-reviews.json'))
