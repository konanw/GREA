"""Link a complete original Creator module table without running its browser entry in Unity."""
import json
from pathlib import Path
from collections import defaultdict
from tempfile import TemporaryDirectory

from grea.recovery.code.js import code_host_cocos24

GRAPH_ROOT = 'Assets/Game/Scripts/SourcePackage/Engine/Library'
PACKAGE_ROOT = 'SourceRecovery/Code/Engine/Library'


def publication_plan(graph, protected):
    modules = {m['id']: m for m in graph['modules']}
    writers = {}
    for module in modules.values():
        for path in module['publications']:
            writers.setdefault(path, []).append(module['id'])
    def protected_reason(path):
        if path in protected:
            return 'existing_runtime_binding'
        if any(path.startswith(p + '.') for p in protected):
            return 'bound_ancestor'
        if any(p.startswith(path + '.') for p in protected):
            return 'bound_descendants'
        return None

    def closure(mid):
        seen, pending, reasons = set(), [mid], set()
        while pending:
            key = pending.pop()
            if key in seen:
                continue
            seen.add(key)
            m = modules[key]
            if m['unavailableCaptures'] or m['environment']:
                reasons.add('external_environment')
            if m['ccReads']:
                reasons.add('requires_engine_state')
            if m['externalWrites'] or m['dynamicImport']:
                reasons.add('shared_mutation_or_dynamic_import')
            reasons.update(reason for p in m['writes'] if (reason := protected_reason(p)))
            if any(p not in m['publications'] for p in m['writes']):
                reasons.add('conditional_engine_write')
            for request in m['imports']:
                target = m['dependencies'].get(request)
                target = str(target) if target else request
                if target in modules:
                    pending.append(target)
                else:
                    reasons.add('external_module')
        return sorted(seen), sorted(reasons)

    plans = {}
    for path, mids in sorted(writers.items()):
        plan = dict(factories=sorted(mids), status='compiled_provider')
        if len(mids) != 1:
            plan.update(reason='multiple_writers')
        elif reason := protected_reason(path):
            plan.update(reason=reason)
            if reason == 'bound_descendants':
                plan['protectedMembers'] = sorted(p for p in protected if p.startswith(path + '.'))
        else:
            reachable, blockers = closure(mids[0])
            plan.update(closure=reachable)
            if blockers:
                plan.update(reason=blockers[0], requirements=blockers)
            else:
                plan['status'] = 'linked_namespace'
        plans[path] = plan
    return plans


def member_plan(graph, protected, providers):
    candidates = defaultdict(list)
    source_roots = {p for p, record in providers.items() if record['status'] == 'linked_namespace'}
    for module in graph['modules']:
        for site in module['sites']:
            path = site['path']
            if (path in protected or any(p.startswith(path + '.') for p in protected) or
                    any(path == p or path.startswith(p + '.') for p in source_roots)):
                continue
            candidates[path].append(dict(site, factory=module['id']))
    unique, conflicts = {}, []
    for path, definitions in sorted(candidates.items()):
        identities = {r['valueEvidence']['sha256'] + ':' + str(r['valueEvidence']['start']) for r in definitions}
        if len(identities) == 1:
            unique[path] = definitions[0]
        else:
            conflicts.append(path)
    return unique, conflicts


def source_units(graph, prefix, plans):
    """Each chunk returns intact source tuples. Shared cache, cycles and import semantics belong to the original loader."""
    chunks, size = [[]], 0
    for m in graph['modules']:
        if m['unavailableCaptures']:
            raise ValueError('Unresolved original Creator module closure')
        if size and size + len(m['tuple'].encode()) > 45000:
            chunks.append([])
            size = 0
        chunks[-1].append(m)
        size += len(m['tuple'].encode())
    units = []
    for i, chunk in enumerate(chunks):
        module = f'{prefix}/table-{i}.js'
        captures = {key: v['code'] for m in chunk for key, v in m['captures'].items()}
        header = ''.join('var ' + name + '=' + v + ';\n' for name, v in sorted(captures.items()))
        fields = ',\n'.join(json.dumps(m['id']) + ':' + m['tuple'] for m in chunk)
        units.append((module, 'define('+json.dumps(module)+',function(require,module,exports){\n'+header+'module.exports={\n'+fields+'\n};\n});\n'))
    driver = prefix + '/loader.js'
    require_chunks = '\n'.join('Object.assign(table,require('+json.dumps(name)+'));' for name, _ in units)
    # An extra entry captures the loader's local require without triggering browser startup.
    capture = '__grea_require__'
    while any(m['id'] == capture for m in graph['modules']):
        capture += '_'
    tree = {}
    for path, plan in plans.items():
        if plan['status'] != 'linked_namespace':
            continue
        parent = tree
        for key in path.split('.')[1:]:
            node = parent.setdefault(key, {'children': {}})
            parent = node['children']
        node['module'] = plan['factories'][0]
    body = ('define('+json.dumps(driver)+',function(require,module,exports){\nvar table={}, load;\n'+require_chunks+'\n'
            'table['+json.dumps(capture)+']=[function(require){load=require;},{}];\n'
            '('+graph['loader']+')(table,{},['+json.dumps(capture)+']);\n'
            'if(typeof load!=="function")throw new Error("Original Creator loader did not expose require");\n'
            'function attach(owner,nodes,provider){Object.keys(nodes).forEach(function(key){var node=nodes[key],id=node.module;\n'
            'function descend(value){if(value!=null)attach(value,node.children,id||provider);return value;}\n'
            'if(!id || id===provider){var old=Object.getOwnPropertyDescriptor(owner,key);if(old && "value" in old)descend(old.value);return;}\n'
            'var failed=false,error;Object.defineProperty(owner,key,{configurable:true,enumerable:true,get:function(){\n'
            'if(failed)throw error;try{load(id);}catch(e){failed=true;error=e;throw e;}\n'
            'var d=Object.getOwnPropertyDescriptor(owner,key);if(!d || !("value" in d))throw new Error("Creator module did not publish "+key);return d.value;},\n'
            'set:function(value){Object.defineProperty(owner,key,{value:value,writable:true,enumerable:true,configurable:true});descend(value);}});});}\n'
            'attach(cc,'+json.dumps(tree,separators=(',',':'))+',null);\nmodule.exports=load;\n});\n')
    units.append((driver,body))
    return units,driver


def compile_library(graph, host, protected):
    from grea.recovery.code.js.code_drafts import prepare
    from grea.recovery.code.js.code_draft_render import full_factory_budget
    identity = graph['evidence']['sha256']
    prefix = 'grea-creator-engine/' + graph['sourceSha256'][:12] + '/' + identity[:16]
    plans = publication_plan(graph, protected)
    info = dict(table=graph['evidence'],loader=graph['loaderEvidence'],originalEntries=graph['entry'],modules=[],
                publications=plans, status='compiled',sourceSha256=graph['sourceSha256'])
    for m in graph['modules']:
        info['modules'].append({k:v for k,v in m.items() if k not in ('tuple','sites')})
    members, conflicts = member_plan(graph, protected, plans)
    info['projectedMembers'] = {p:{k:v for k,v in d.items() if k!='code'} for p,d in members.items()}
    for path, definition in info['projectedMembers'].items():
        owner = path.rpartition('.')[0]
        calls = []
        for call in definition.get('receiverCalls', []):
            target = owner+'.'+call['member']
            binding = 'runtime_lookup'
            if target in members:
                binding = 'projected_member'
            elif target in protected:
                binding = 'host_binding'
            calls.append(dict(call, receiverMember=target, binding=binding))
        if calls:
            definition['receiverCalls'] = calls

    info['conflictingMemberWriters'] = conflicts
    unavailable = sorted({name for m in graph['modules'] for name in m['unavailableCaptures']} | set(graph['loaderUnavailable']))
    if unavailable:
        info.update(status='unresolved_lexical_captures',unavailable=unavailable)
        for plan in plans.values():
            plan.update(status='unlinked',reason=info['status'])
        return {},'',info
    units, driver = source_units(graph,prefix,plans)
    member_modules = []
    # Preserve identity when two exports point at the same original function.
    values = defaultdict(list)
    for path, site in members.items():
        values[(site['factory'],site['valueEvidence']['start'])].append((path,site))
    batches, statements = [], []
    for group in values.values():
        setters = '='.join(p for p,_ in group)
        statements.append(setters+'='+group[0][1]['code']+';')
        if len(statements) == 40:
            batches.append(statements)
            statements = []
    if statements:
        batches.append(statements)
    for i, statements in enumerate(batches):
        name = f'{prefix}/members-{i}.js'
        units.append((name, 'define('+json.dumps(name)+',function(require,module,exports){\n'+'\n'.join(statements)+'\n});\n'))
        member_modules.append(name)
    info['driverModule']=driver
    output, registration = {}, []
    with TemporaryDirectory(prefix='grea-creator-library-') as temp:
        for i,(name,body) in enumerate(units):
            path=Path(temp).resolve() / 'unit.js'
            raw=(body+'require('+json.dumps(name)+');\n').encode()
            path.write_bytes(raw)
            with full_factory_budget():
                draft=prepare(path,host_profile=code_host_cocos24.PROFILE_NAME,shared_runtime=host)
            profile=draft['report']['hostProfile']
            factory,=profile['rootFactories']
            if factory['packageId']!=name:
                raise ValueError('Creator module table factory identity differs')
            registration.append('            V.DefineModule('+json.dumps(name)+', (object)'+profile['namespace']+'.'+factory['targetClass']+'.Create());')
            base=draft['report']['draftRoot']+'/'
            files={f'{GRAPH_ROOT}/{graph["sourceSha256"][:12]}/{identity[:16]}/{i}/'+k[len(base):]:v for k,v in draft['files'].items()
                   if k.startswith(base) and not k.startswith(base+'Support/') and k.endswith('.cs')}
            if not files or any(b'#error ' in v for v in files.values()):
                raise ValueError('Creator engine library contains an uncompiled source factory')
            output.update(files)
            output[PACKAGE_ROOT+'/'+name]=raw
    required = set(members) | {p for p,x in plans.items() if x['status']=='linked_namespace' and p.count('.')>1}
    registration.extend('            V.DeclareHostPath('+json.dumps(p)+');' for p in sorted(required))
    registration.extend('            V.RequireModule('+json.dumps(n)+', null);' for n in [driver,*member_modules])
    info['csharpFiles']=sum(k.endswith('.cs') for k in output)
    info['compiledFactories']=len(graph['modules'])
    return output,'\n'.join(registration),info
