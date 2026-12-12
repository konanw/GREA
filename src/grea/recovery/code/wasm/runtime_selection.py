"""Expand a scoped assembly replay from source method identities and previously proven calls."""
from collections import defaultdict, deque
import hashlib
import json
from pathlib import Path

from grea.kernel.io import inside, safe
from .candidate_corpus import matched_body_status
from .constraint_dependencies import closed_operands, closed_targets, contract_sites, nested_targets
from .component_constructors import ImplicitConstructors, bound_calls, implicit_base_chains
from .runtime_dispatch import (CollectionRegistration, CollectionSites, RuntimeDispatch, collection_dispatch_targets,
                               constructed_collection_targets,
                               collection_sites, dispatch_sites, factory_argument_sites, factory_dispatch_sites,
                               forwarded_factory_targets, ordinary_call_sites, source_resolver)
from grea.recovery.code.wasm.corpus_replay import file_pin, hash_file, read_spec

COMPLETE = {'matched_nonempty', 'matched_original_noop', 'reviewed_body', 'runtime_delegate'}
GAME = {'game-business', 'platform-basic', 'generated-protocol'}
# Methods one selection may try to lower again from the original, counting those that yield no body. Each
# body that enters the selection is pinned and replayed independently; the bound only stops a runaway closure.
REFRESH_BUDGET = 8192


def checked(path, digest):
    if hash_file(path) != digest:
        raise ValueError('Runtime selection evidence digest differs: ' + path.name)
    return path


def body_pin(row):
    return {k:row.get(k) for k in ('assembly','typeIndex','token','status','sourceBody','fragmentSha256')}


def same_original_body(prior, current):
    # Partial ledgers can additionally store a byte count. The digest pins the entire function body.
    return (all(prior.get(k) == current.get(k) and bool(prior.get(k)) for k in ('segmentSha256','sha256'))
            and (prior.get('functionIndex') is None or prior['functionIndex'] == current.get('functionIndex')))


def empty_base_bodies(chains, resolver, assemblies, segments, original, read):
    """Recheck each distinct parent in batches. A chain with any unproved effect is ineligible."""
    bodies, edges = {}, set()
    indices = sorted({i for chain in chains.values() for i in chain})
    for start in range(0,len(indices),1024):
        batch = indices[start:start+1024]
        rows = read(batch)
        for i in batch:
            row = rows.get(i)
            if not row or row.get('kind') != 'empty-constructor' or row['source'] or row.get('baseConstructor'):
                continue
            m = resolver.metadata['methods'][i]
            ti = m['declaringType']
            if (row['metadataMethodIndex'] != i or row['typeIndex'] != ti or row['token'] != m['token']
                    or row['segmentSha256'] not in segments):
                raise ValueError(f'Implicit base constructor differs from original metadata: {i}')
            if resolver.metadata['types'][ti]['genericContainerIndex'] >= 0 and not row.get('sharedImplementations'):
                continue
            body = dict(assembly=assemblies[ti],typeIndex=ti,token=m['token'],status='matched_original_noop',
                        sourceBody={k:row[k] for k in ('functionIndex','segmentSha256','sha256')},
                        fragmentSha256=hashlib.sha256(row['source'].encode()).hexdigest())
            prior = original.get(i)
            if prior and (any(prior[k]!=body[k] for k in ('assembly','typeIndex','token'))
                    or prior['sourceBody'] and not same_original_body(prior['sourceBody'], body['sourceBody'])
                    or prior['status'] in COMPLETE and any(prior[k]!=body[k] for k in ('status','fragmentSha256'))):
                raise ValueError(f'Implicit base constructor differs from the pinned body: {i}')
            bodies[i] = body
    for caller, chain in chains.items():
        if all(i in bodies for i in chain):
            edges.update(zip((caller,*chain[:-1]),chain))
    return edges, bodies


def check_contract_body(index, original, pin, segments, delegate, review):
    """Tie an owner- or review-provided body to the previous source identity and final replay pin."""
    old=original['sourceBody']
    new=pin['sourceBody']
    if (not old or not new or new['segmentSha256'] not in segments or
            any(original[k]!=pin[k] for k in ('assembly','typeIndex','token')) or
            old.get('functionIndex') is not None and new.get('functionIndex') is not None and old['functionIndex']!=new['functionIndex'] or
            any(not old.get(k) or old[k]!=new.get(k) for k in ('sha256','segmentSha256'))):
        raise ValueError(f'Runtime contract differs from the original method: {index}')
    if pin['status']=='runtime_delegate':
        if (not delegate or delegate.get('kind') not in ('runtime-delegate-constructor','runtime-delegate-invoke') or
                delegate['metadataMethodIndex']!=index or delegate['typeIndex']!=pin['typeIndex'] or delegate['token']!=pin['token'] or
                any(new.get(k)!=delegate[k] for k in ('functionIndex','segmentSha256','sha256')) or
                hashlib.sha256(delegate['source'].encode()).hexdigest()!=pin['fragmentSha256']):
            raise ValueError(f'Missing matching runtime delegate proof: {index}')
    elif (pin['status']!='reviewed_body' or not review or review['metadataMethodIndex']!=index or
            review['bodySha256']!=new['sha256'] or review['moduleSha256']!=new['segmentSha256'] or
            review['body']['sha256']!=pin['fragmentSha256']):
        raise ValueError(f'Missing matching source method review: {index}')


def open_corpus(base, pin, source, components=False, dispatch=False, ordinary=False, constraints=False):
    pin = file_pin(pin)
    path = safe(base/pin['path'])
    report = read_spec(path, pin['sha256'])
    if report.get('status') != 'exported_candidates':
        raise ValueError('Runtime selection requires a completed candidate export')
    folder = path.parent
    pins = report['catalogPins']
    def catalog(name):
        return checked(inside(folder, name), pins[name])
    identity = json.loads(catalog('identity.json').read_bytes())['source']
    for key in ('metadata', 'dump'):
        if source[key]['sha256'] != identity[key]['sha256']:
            raise ValueError('Runtime selection original source differs: ' + key)
    if ([r['sha256'] for r in source['segments']] != [r['sha256'] for r in identity['segments']] or
            source['metadataRegistrationAddress'] != identity['metadataRegistrationAddress'] or
            source['codeRegistrationAddress'] != identity['codeRegistrationAddress']):
        raise ValueError('Runtime selection original code registration differs')

    return catalog, fragment_reader(folder, catalog, report, components, dispatch, ordinary, constraints)


def fragment_facts(item, components=False, dispatch=False):
    calls = set(item.get('dependenciesNotClaimedRestored', []))
    if item.get('baseConstructor'):
        calls.add(item['baseConstructor']['metadataMethodIndex'])
    state = item.get('stateIR', {})
    initialized = {op['typeIndex'] for op in state.get('operations', [])
                   if op['kind'] == 'class-initialization' and
                   (op.get('implicitInSource') is True or op.get('explicitRuntimeHelper') is True)}
    arguments = set()
    for init in state.get('metadataInitializers', []):
        usage = init.get('usage', {})
        for arg in usage.get('classArguments', []) + usage.get('methodArguments', []):
            if 'typeDefinitionIndex' in arg:
                arguments.add(arg['typeDefinitionIndex'])
    bound = bound_calls(item) if components else ()
    enumerates_values = components and dispatch and any(
        op['kind'] == 'enumerator-current' and op.get('member') == 'Current.@Value' for op in state.get('operations', ()))
    return (calls, arguments, initialized, bound, dispatch_sites(item) if dispatch else (),
            factory_dispatch_sites(item,bound) if bound and dispatch else (), enumerates_values)


def source_initializers(manifest, source, method_ids, *, receiver_owners=None):
    """Lower reached methods at the current call depth from the original source."""
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace
    from .state_fragments import prepare
    with TemporaryDirectory() as tmp:
        output = Path(tmp).resolve(strict=True)/'fragments'
        result = prepare(SimpleNamespace(manifest=manifest,output=output), dict(source,methods=method_ids), receiver_owners=receiver_owners)
        report = json.loads(Path(result['report']).read_bytes())
        return {r['metadataMethodIndex']:r for r in report['methods']}


def emitted_factory_calls(catalog, facts, reader, wrappers, selected, members, visited):
    """Bind closed calls in emitted members to the same factory that was reached from a root."""
    pins = {}
    with catalog('methods.jsonl').open() as stream:
        for line in stream:
            row = json.loads(line)
            i = row['metadataMethodIndex']
            if (row['status'] == 'matched_nonempty' and row.get('target')
                    and (row['typeIndex'] in selected or i in members)):
                pins[i] = body_pin(row)
    if wrappers - pins.keys():
        raise ValueError('Factory wrapper lacks an emitted source body in the selected types')

    def calls(i):
        return facts(pins[i]['typeIndex'], i)[3]

    inner = {i:[site for site in calls(i) if site[0] in reader.activate] for i in wrappers}
    if not all(inner.values()):
        raise ValueError('Emitted factory wrapper lacks a bound Activator call')
    proofs = []
    used = set(wrappers)
    for i in sorted(pins.keys() - visited):
        for site in calls(i):
            if site[0] not in wrappers or site[1] is None:
                continue
            for proof in reader.discover(i, [site], inner.__getitem__):
                if proof.get('wrapper') != site[0] or proof.get('factoryMethod') not in reader.activate:
                    continue
                if site[2] is not None:
                    proof['wrapperMethodInfoAddress'] = site[2]
                proofs.append(proof)
                used.add(i)
    for i in used:
        actual = facts(pins[i]['typeIndex'], i, wrapper=True)
        expected = {k:pins[i][k] for k in ('typeIndex','token','status','sourceBody','fragmentSha256')}
        if actual != expected:
            raise ValueError(f'Factory call evidence differs from the emitted member: {i}')
    return proofs, {i:pins[i] for i in used}


def emitted_constructor_calls(catalog, folder, requested, selected, assemblies, metadata, read):
    """Re-read emitted callers and bind only the allocations proved by their original bodies."""
    pins = {}
    with catalog('methods.jsonl').open() as stream:
        for line in stream:
            row = json.loads(line)
            i = row['metadataMethodIndex']
            if i not in requested:
                continue
            if (i in pins or row['typeIndex'] not in selected or row['status'] != 'matched_nonempty'
                    or not row.get('target') or row['assembly'] != assemblies[row['typeIndex']]):
                raise ValueError(f'Constructor caller is not an emitted member of a selected type: {i}')
            target = row['target']
            checked(inside(folder, target['path']), target['sha256'])
            pins[i] = body_pin(row)
    if pins.keys() != requested:
        raise ValueError('Missing emitted constructor caller')
    rows = read(sorted(requested))
    sites = []
    for i, pin in pins.items():
        row = rows.get(i)
        if (not row or row['metadataMethodIndex'] != i or row['typeIndex'] != pin['typeIndex']
                or row['token'] != pin['token'] or row['token'] != metadata[i]['token']
                or not pin['sourceBody'] or not same_original_body(pin['sourceBody'],row)
                or hashlib.sha256(row['source'].encode()).hexdigest() != pin['fragmentSha256']):
            raise ValueError(f'Emitted constructor caller differs from its original body: {i}')
        calls = set(row.get('dependenciesNotClaimedRestored', ()))
        for op in row.get('stateIR', {}).get('operations', ()):
            kind = op['kind']
            if kind not in ('construct','construct-inlined-empty'):
                continue
            target = op['metadataMethodIndex']
            if (target not in calls or not 0 <= target < len(metadata) or metadata[target]['name'] != '.ctor'
                    or metadata[target]['flags'] & 0x10):
                raise ValueError(f'Emitted allocation differs from its source constructor: {i}')
            native = op['constructor'] if kind == 'construct-inlined-empty' else op['source']
            sites.append(dict(caller=i,constructor=target,instruction=op['instruction'],kind=kind,source=native))
    return sites, pins


def fragment_reader(folder, catalog, report, components, dispatch, ordinary=False, constraints=False):
    # A corpus can be moved: resolve artifacts relative to the pinned batch receipts.
    plan = json.loads(catalog('plan.json').read_bytes())
    batch_for = {ti: batch['batch'] for batch in plan['batches'] for ti in batch['typeIndices']}
    receipts = {r['batch']: r for r in report['batches']}
    loaded = set()
    edges = {}
    runtime_delegates = {}
    wrapper_pins = {}
    operand_sites = {}
    dictionary_sites = {}
    member_calls = {}
    closed_sites = {}
    def load_batch(number):
        if number in loaded:
            return
        row = receipts[number]
        receipt = inside(folder, row['receipt'])
        data = json.loads(checked(receipt, row['sha256']).read_bytes())
        for rel, digest in data['artifacts'].items():
            if Path(rel).name == 'owner-candidates.json' and report.get('statuses',{}).get('runtime_delegate'):
                report_path=inside(receipt.parent,rel)
                for owner in json.loads(checked(report_path,digest).read_bytes())['owners']:
                    if owner.get('candidate') and (not owner.get('memberFragment') or owner.get('embeddedIn')):
                        for method in owner.get('runtimeDelegateMethods',[]):
                            i=method['metadataMethodIndex']
                            if i in runtime_delegates or method['typeIndex']!=owner['typeIndex']:
                                raise ValueError(f'Duplicate or misowned delegate evidence: {i}')
                            runtime_delegates[i]=method
                            edges.setdefault(i,fragment_facts(method,components,dispatch))
                continue
            if Path(rel).name != 'method-fragments.json':
                continue
            fragment = inside(receipt.parent, rel)
            for item in json.loads(checked(fragment, digest).read_bytes())['methods']:
                i = item['metadataMethodIndex']
                if i in edges:
                    raise ValueError(f'Duplicate runtime method evidence: {i}')
                edges[i] = fragment_facts(item, components, dispatch)
                if constraints:
                    sites = closed_operands(item)
                    if sites:
                        closed_sites[i] = sites
                if ordinary or constraints:
                    member_calls[i] = ordinary_call_sites(item)
                if components and (edges[i][3] or dispatch and (edges[i][4] or edges[i][6])):
                    if dispatch:
                        operand_sites[i] = factory_argument_sites(item)
                        dictionary_sites[i] = collection_sites(item)
                    wrapper_pins[i] = dict(typeIndex=item['typeIndex'],token=item['token'],status=matched_body_status(item),
                        sourceBody={k:item[k] for k in ('functionIndex','segmentSha256','sha256')},
                        fragmentSha256=hashlib.sha256(item['source'].encode()).hexdigest())
        loaded.add(number)

    def facts(ti, method, *, delegate=False, wrapper=False, operands=False, collections=False, call_sites=False, closed=False):
        if ti in batch_for:
            # A type no batch of this corpus covers (an archived type) has no recorded facts.
            load_batch(batch_for[ti])
        if closed:
            return closed_sites.get(method, ())
        if call_sites:
            return member_calls.get(method, ())
        if delegate:
            return runtime_delegates.get(method)
        if wrapper:
            return wrapper_pins.get(method)
        if collections:
            return dictionary_sites.get(method, CollectionSites())
        if operands:
            return operand_sites.get(method, ((),()))
        return edges.get(method, (None, (), (), (), (), (), False))

    return facts


def newly_complete_callers(before, after, owners):
    """Select previously incomplete emitted members whose original function is unchanged."""
    gaps = {}
    with before('methods.jsonl').open() as stream:
        for line in stream:
            row = json.loads(line)
            if (row['typeIndex'] in owners and row['status'] in ('partial_body', 'unrestored_body')
                    and row.get('sourceBody') and row.get('target')):
                index = row['metadataMethodIndex']
                if index in gaps:
                    raise ValueError(f'Duplicate baseline caller {index}')
                gaps[index] = body_pin(row)
    recovered = set()
    with after('methods.jsonl').open() as stream:
        for line in stream:
            row = json.loads(line)
            index = row['metadataMethodIndex']
            if index not in gaps or row['status'] != 'matched_nonempty' or not row.get('target'):
                continue
            prior = gaps[index]
            if (index in recovered or any(row[k] != prior[k] for k in ('typeIndex', 'token', 'assembly'))
                    or not row.get('fragmentSha256') or not row.get('sourceBody')
                    or not same_original_body(prior['sourceBody'], row['sourceBody'])):
                raise ValueError(f'Newly complete caller differs from its original method: {index}')
            recovered.add(index)
    return sorted(recovered)


def read_wrappers(sites, eligible, cache, read_archived, usable, facts_of):
    """Lower the archived generic helpers one caller invokes, before the caller asks what they construct.

    The traversal lowers an archived method when it reaches it, one layer after its caller was read; a
    helper such as `Register<T>() where T : new()` would then hide the types its caller passes to it."""
    ids = sorted({site[0] for site in sites if site[1] is not None and site[0] in eligible and site[0] not in cache})
    if not ids:
        return
    if len(cache) + len(ids) > 1024:
        raise ValueError('Archived factory wrapper budget exceeded')
    rows = read_archived(ids)
    for i in ids:
        row = rows.get(i)
        cache[i] = facts_of(row) if row and usable(i, row) else None


class AheadReads:
    """Rows of original methods, each request read together with the methods expected to be asked for next.

    One read costs seconds whatever it lowers, and a traversal that asks for its methods one at a time
    spends nearly all of its time on that fixed cost. A row read ahead of its request is used only when
    `accept` holds for it; otherwise the method is read alone, exactly as without this class. Reading
    ahead can therefore make a selection faster but cannot change what it selects."""
    BATCH = 1024
    HELD = 16384

    def __init__(self, read, ahead):
        self.read, self.ahead = read, ahead
        self.rows, self.alone, self.skipped, self.waiting = {}, set(), set(), deque()

    def get(self, i, accept):
        if i not in self.rows:
            ids = [i]
            if len(self.rows) < self.HELD:
                self.waiting.extend(self.ahead(i))
                chosen = {i}
                while self.waiting and len(ids) < self.BATCH:
                    j = self.waiting.popleft()
                    if j not in chosen and j not in self.rows and j not in self.skipped:
                        chosen.add(j)
                        ids.append(j)
            rows = None
            if len(ids) > 1:
                try:
                    rows = self.read(sorted(ids))
                except Exception:
                    # A method nobody asked for must not decide whether the requested one can be read.
                    self.skipped.update(ids[1:])
                    ids = [i]
            if rows is None:
                rows = self.read(ids)
                self.alone.add(i)
            for j in ids:
                self.rows[j] = rows.get(j)
        row = self.rows[i]
        if i not in self.alone and not (row and accept(row)):
            row = self.rows[i] = self.read([i]).get(i)
            self.alone.add(i)
        return row


def expand(selection, base, scope, source, *, read_archived=None, source_root=None):
    if not isinstance(selection, dict) or set(selection) - {'includeInitializationDependencies', 'includeArchivedInitializers', 'includeArchivedFactoryDispatch', 'includeArchivedOrdinaryCalls', 'includeSameTypeArchivedCalls', 'refreshInitializerBodies', 'refreshOrdinaryBodies', 'rootCorpus', 'rootCallDepths', 'includeComponentConstructors', 'includeActivatorConstructors', 'emittedFactoryCallers', 'emittedConstructorCallers', 'constrainedFactoryMethods', 'newlyCompleteCallers', 'virtualDispatchRoots', 'includeVirtualDispatchDependencies', 'includeBaseTypes', 'includeInstantiatedArchivedDispatch'} != {'corpus', 'rootMethods', 'callDepth'}:
        raise ValueError('Expected corpus, rootMethods and callDepth for runtime selection')
    initialization = selection.get('includeInitializationDependencies', False)
    if type(initialization) is not bool:
        raise ValueError('Expected a boolean includeInitializationDependencies')
    include_archived = selection.get('includeArchivedInitializers', False)
    if type(include_archived) is not bool or include_archived and (not initialization or not read_archived):
        raise ValueError('Archived initializer selection requires initialization dependencies and raw source')
    refresh = selection.get('refreshInitializerBodies', False)
    if type(refresh) is not bool or refresh and (not initialization or not read_archived):
        raise ValueError('Refreshing constructors requires initialization dependencies and raw source')
    refresh_calls = selection.get('refreshOrdinaryBodies', False)
    if type(refresh_calls) is not bool or refresh_calls and not read_archived:
        raise ValueError('Refreshing ordinary methods requires raw source')
    include_archive_calls = selection.get('includeArchivedOrdinaryCalls', False)
    if type(include_archive_calls) is not bool or include_archive_calls and not read_archived:
        raise ValueError('Archived ordinary calls require original method bodies')
    same_type_calls = selection.get('includeSameTypeArchivedCalls', False)
    if type(same_type_calls) is not bool or same_type_calls and not include_archive_calls:
        raise ValueError('Same-type archived calls require archived ordinary call bindings')
    base_types = selection.get('includeBaseTypes', False)
    if type(base_types) is not bool or base_types and source_root is None:
        raise ValueError('Base type selection requires original metadata')
    components = selection.get('includeComponentConstructors',False)
    if type(components) is not bool or components and (not initialization or source_root is None):
        raise ValueError('Component construction requires initialization dependencies and original metadata')
    factories = selection.get('includeActivatorConstructors',False)
    if type(factories) is not bool or factories and (not initialization or source_root is None):
        raise ValueError('Activator construction requires initialization dependencies and original metadata')
    emission = selection.get('emittedFactoryCallers')
    wrapper_ids = set()
    if 'emittedFactoryCallers' in selection:
        if (not factories or not read_archived or not isinstance(emission,dict)
                or emission.keys() != {'corpus','wrapperMethods'}):
            raise ValueError('Emitted factory callers require a source corpus, wrappers and original Activator construction')
        wrapper_list = emission['wrapperMethods']
        if (not isinstance(wrapper_list,list) or not 1 <= len(wrapper_list) <= 256
                or any(type(i) is not int or i < 0 for i in wrapper_list) or len(set(wrapper_list)) != len(wrapper_list)):
            raise ValueError('Expected distinct emitted factory wrapper methods')
        file_pin(emission['corpus'])
        wrapper_ids = set(wrapper_list)
    emitted = selection.get('emittedConstructorCallers')
    caller_ids = set()
    if 'emittedConstructorCallers' in selection:
        if (not initialization or not read_archived or source_root is None or not isinstance(emitted,dict)
                or emitted.keys() != {'corpus','methods'}):
            raise ValueError('Emitted constructor callers require initialization, original bodies and a pinned corpus')
        ids = emitted['methods']
        if (not isinstance(ids,list) or not 1 <= len(ids) <= 256 or any(type(i) is not int or i < 0 for i in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError('Expected distinct bounded emitted constructor callers')
        file_pin(emitted['corpus'])
        caller_ids = set(ids)
    construction = components or factories
    if {'archivedInitializerMethods', 'archivedDispatchBindings', 'archivedOrdinaryCallBindings'} & scope.keys():
        raise ValueError('Runtime selection derives archived member identities from its roots')
    roots, depth = selection['rootMethods'], selection['callDepth']
    if (not isinstance(roots, list) or not 1 <= len(roots) <= 256 or
            any(type(i) is not int or i < 0 for i in roots) or len(roots) != len(set(roots))
            or type(depth) is not int or not (0 if initialization else 1) <= depth <= 64):
        raise ValueError('Invalid runtime selection roots or call depth')
    dispatch_roots = selection.get('virtualDispatchRoots', [])
    if (not isinstance(dispatch_roots,list) or any(type(i) is not int or i not in roots for i in dispatch_roots)
            or len(set(dispatch_roots))!=len(dispatch_roots)
            or dispatch_roots and (not initialization or source_root is None)):
        raise ValueError('Expected explicit virtual dispatch roots with initialization dependencies and source metadata')
    follow_dispatch = selection.get('includeVirtualDispatchDependencies', False)
    if type(follow_dispatch) is not bool or follow_dispatch and (not initialization or source_root is None):
        raise ValueError('Following virtual dependencies requires initialization dependencies and original metadata')
    constraint_methods = selection.get('constrainedFactoryMethods', [])
    if ('constrainedFactoryMethods' in selection and (not factories or not follow_dispatch or not read_archived
            or not isinstance(constraint_methods, list) or not 1 <= len(constraint_methods) <= 256
            or any(type(i) is not int or i < 0 for i in constraint_methods)
            or len(set(constraint_methods)) != len(constraint_methods))):
        raise ValueError('Constrained factories require distinct reached methods, Activator and virtual dispatch')
    dispatch = follow_dispatch or bool(dispatch_roots)
    include_archive_dispatch=selection.get('includeArchivedFactoryDispatch',False)
    if type(include_archive_dispatch) is not bool or include_archive_dispatch and not (include_archived and factories and follow_dispatch):
        raise ValueError('Archived factory interfaces require original construction, initialization and dispatch evidence')
    instantiated_dispatch = selection.get('includeInstantiatedArchivedDispatch', False)
    if type(instantiated_dispatch) is not bool or instantiated_dispatch and not include_archive_dispatch:
        raise ValueError('Dispatch on instantiated archived types requires archived factory dispatch')
    overrides = selection.get('rootCallDepths', {})
    if (not isinstance(overrides, dict) or not overrides.keys() <= {str(i) for i in roots}
            or any(type(n) is not int or not 0 <= n <= 64 for n in overrides.values())):
        raise ValueError('Expected ordinary call depths for explicit runtime roots')
    if not isinstance(scope.get('typeIndices'), list):
        raise ValueError('Runtime selection requires an explicit baseline type selection')
    pin = file_pin(selection['corpus'])
    catalog, facts = open_corpus(base, pin, source, construction, dispatch, include_archive_calls, bool(constraint_methods))

    families = defaultdict(set)
    owners = {}
    archived_owners = {}
    assemblies = {}
    with catalog('owners.jsonl').open() as stream:
        for line in stream:
            row = json.loads(line)
            assemblies[row['typeIndex']] = row['assembly']
            target = row['target']
            if (include_archived or include_archive_calls) and row['assembly'] in scope['assemblies'] and row['category']=='archive-only':
                archived_owners[row['typeIndex']] = row['assembly']
            if row['assembly'] in scope['assemblies'] and row['category'] in GAME and target:
                key = (row['assembly'], target['path'])
                owners[row['typeIndex']] = key
                families[key].add(row['typeIndex'])
    delta = selection.get('newlyCompleteCallers')
    derived = []
    root_catalog = None
    root_facts = facts
    if 'rootCorpus' in selection:
        root_catalog, root_facts = open_corpus(base, selection['rootCorpus'], source, construction, dispatch, include_archive_calls, bool(constraint_methods))
    if 'newlyCompleteCallers' in selection:
        if (not root_catalog or not isinstance(delta, dict) or delta.keys() != {'baselineCorpus', 'callDepth'}
                or type(delta['callDepth']) is not int or not 1 <= delta['callDepth'] <= 64):
            raise ValueError('Newly complete caller selection requires rootCorpus, baselineCorpus and a positive call depth')
        before, _ = open_corpus(base, delta['baselineCorpus'], source)
        derived = newly_complete_callers(before, root_catalog, owners)
        extra = sorted(set(derived) - set(roots))
        if len(roots) + len(extra) > 256:
            raise ValueError('Newly complete callers exceed the runtime root budget')
        roots = [*roots, *extra]
        overrides = {**{str(i):delta['callDepth'] for i in extra}, **overrides}
    budgets = {i:overrides.get(str(i), depth) for i in roots}
    max_depth = max(budgets.values())
    methods = {}
    constructors = set()
    initializer_tokens = {}
    archive_tokens = {}
    archive_dispatch_tokens = {}
    ordinary_archive_members, archive_call_tokens = {}, {}
    archive_call_sites = set()
    refreshed_call_sites = {}
    initializers = {}
    root_bodies = {}
    root_ids = set(roots)
    contract_origins = {}
    ordinary_candidates = {}
    with catalog('methods.jsonl').open() as stream:
        for line in stream:
            row = json.loads(line)
            index = row['metadataMethodIndex']
            if index in methods:
                raise ValueError(f'Duplicate runtime method index: {index}')
            methods[index] = (row['typeIndex'], row['status'])
            if (refresh_calls and row['typeIndex'] in owners and row['status'] in ('partial_body','unrestored_body')
                    and row.get('name') not in ('.ctor','.cctor')):
                ordinary_candidates[index] = body_pin(row)
            if index in ordinary_candidates or index in root_ids or initialization and row.get('name')=='.ctor' and row['typeIndex'] in owners:
                contract_origins[index]=body_pin(row)
            if initialization and row.get('name') == '.ctor':
                constructors.add(index)
            if refresh and row['typeIndex'] in owners and row.get('name') in ('.ctor','.cctor'):
                initializer_tokens[index] = row['token']
            if initialization and row.get('name') == '.cctor':
                owner = row['typeIndex']
                if owner in initializers:
                    raise ValueError(f'Ambiguous type initializer for source type {owner}')
                initializers[owner] = index
            if row['typeIndex'] in archived_owners:
                if row.get('name') in ('.ctor','.cctor'):
                    if include_archived:
                        archive_tokens[index] = row['token']
                elif include_archive_calls:
                    ordinary_archive_members[index] = row['token']
            if index in root_ids:
                root_bodies[str(index)] = body_pin(row)
    refreshed_bodies = {}
    reached_bodies = {}
    previous_ordinary = set()
    if root_catalog:
        updated = {}
        with root_catalog('methods.jsonl').open() as stream:
            for line in stream:
                row = json.loads(line)
                index = row['metadataMethodIndex']
                if index not in root_ids:
                    # An already lowered ordinary callee can acquire a more faithful C#
                    # body and different call edges while its original WASM stays identical.
                    if (refresh_calls and index in methods and row['typeIndex'] in owners
                            and row['status'] in ('matched_nonempty','matched_original_noop')
                            and methods[index][1] == row['status'] and row.get('name') not in ('.ctor','.cctor')):
                        previous_ordinary.add(index)
                    if (row['status'] in COMPLETE and (index in ordinary_candidates or index in previous_ordinary or factories and row['typeIndex'] in owners or
                            dispatch and row['typeIndex'] in scope['typeIndices'])):
                        refreshed_bodies[index] = body_pin(row)
                    continue
                original = root_bodies.get(str(index))
                if (not original or str(index) in updated or row['status'] not in COMPLETE or
                        any(original[key] != row[key] for key in ('assembly','typeIndex','token')) or
                        not row['sourceBody'] or (not original['sourceBody'] and index not in ordinary_candidates) or
                        original['sourceBody'] and any(not original['sourceBody'].get(key) or original['sourceBody'][key] != row['sourceBody'].get(key)
                                                       for key in ('sha256','segmentSha256'))):
                    raise ValueError(f'Updated runtime root {index} differs from the original method or is incomplete')
                updated[str(index)] = body_pin(row)
                methods[index] = (row['typeIndex'],row['status'])
        if updated.keys() != root_bodies.keys():
            raise ValueError('Missing updated runtime roots')
        root_bodies = updated
    for i in roots:
        if i not in methods or methods[i][0] not in owners or (methods[i][1] not in COMPLETE and i not in ordinary_candidates):
            raise ValueError(f'Runtime root {i} has no complete body in the requested source assemblies')

    check_bases = refresh and source_root is not None
    resolver = source_resolver(source_root,source) if construction or dispatch or check_bases or emitted or base_types else None
    virtual = RuntimeDispatch(resolver,set(scope['typeIndices']).intersection(owners)) if dispatch else None
    virtual_edges = []
    factory_reader = ImplicitConstructors(resolver,assemblies,components=components,factories=factories) if construction else None
    component_proofs = []
    factory_proofs = []
    def use_refreshed(i):
        if i in refreshed_bodies:
            pin = refreshed_bodies[i]
            if (pin['typeIndex'] != methods[i][0] or resolver and pin['token'] != resolver.metadata['methods'][i]['token']
                    or pin['assembly'] != assemblies[pin['typeIndex']]):
                raise ValueError('Reached implementation pin differs from original metadata')
            reached_bodies[i] = pin
            methods[i] = (pin['typeIndex'],pin['status'])

    source_facts, raw_attempts = {}, set()
    empty_constructor_pins = {}
    contract_methods = set()
    reviews = {r['metadataMethodIndex']:r for r in source.get('reviewedMethods',[])}
    def helper_facts(i):
        ti,status = methods[i]
        if i in source_facts:
            return source_facts[i]
        if factories and i in refreshed_bodies:
            return root_facts(ti,i)
        if ti in owners and status in COMPLETE:
            return (root_facts if i in root_ids or i in reached_bodies else facts)(ti,i)
        if wrapper_facts.get(i):
            return wrapper_facts[i]
        return (None, (), (), (), (), (), False)

    wrapper_facts = {}
    def helper_calls(i):
        return helper_facts(i)[3]

    factory_sites = {}
    factory_dispatch = []
    argument_dispatch = []
    collection_dispatch = []
    constructed_dispatch = []
    instantiated_edges = []
    unbuilt_initializers = {}
    instantiated_types, dispatched_sites, selected_builders = {}, {}, set()
    generated_types, archived_sites = {}, {}
    def instantiate(constructor):
        """Let an archived class whose constructor is generated answer the slots that reached code calls.

        Slots that an archived class declares are answered by every such class: the archived hierarchy and its
        callers are reached together. Slots that a selected class or interface declares are called all over
        the selected code, so only a class that selected code itself constructs answers those; following what
        archived members instantiate there would pull in the archive class by class."""
        receiver = methods[constructor][0]
        if (constructor not in archived_bodies or constructor not in archive_tokens or constructor not in constructors
                or constructor not in visited):
            return
        if receiver not in generated_types:
            generated_types[receiver] = constructor
            for site, caller in sorted(archived_sites.items()):
                instantiated_targets(caller, site, receiver)
        if receiver not in instantiated_types and constructor in selected_builders:
            instantiated_types[receiver] = constructor
            for site, caller in sorted(dispatched_sites.items()):
                instantiated_targets(caller, site, receiver)

    def instantiated_targets(caller, site, receiver):
        """The members an instantiated archived class supplies for a slot the selected code calls.

        Only its reached constructors are generated for an archived class, so a call through a base class or
        an interface would find no body. Which object reaches which call site is not proved; the class is
        instantiated and the slot is called, which is what the original needs to be able to answer."""
        for edge in virtual.implementations(site, receiver=receiver):
            target = edge['implementation']
            if target not in methods or methods[target][0] not in archived_owners and methods[target][0] not in owners:
                continue
            instantiated_edges.append(dict(edge, caller=caller))
            if len(instantiated_edges) > 4096:
                raise ValueError('Dispatch on instantiated archived types exceeds the selection budget')
            if methods[target][0] in archived_owners and target not in archive_dispatch_tokens:
                archive_dispatch_tokens[target] = resolver.metadata['methods'][target]['token']
                visited.discard(target)
            use_refreshed(target)
            initialization_edges.add((caller, target, 'instantiated-type-dispatch'))
            queue.appendleft(target)
    refreshed_constructions = {}
    refreshed_collections = {}
    refreshed_operands = {}
    def factory_pin(i):
        pin = refreshed_bodies.get(i) or root_bodies.get(str(i))
        if not pin:
            # The same corpus the caller read this method's sites from: a root's type can lie outside the
            # batches of the selection corpus.
            reader = root_facts if i in root_ids else facts
            pin = reader(methods[i][0],i,wrapper=True)
        return pin if pin and pin['status'] in ('matched_nonempty','matched_original_noop') else None

    queue, next_layer, distance = deque(), set(), 0
    examined = set()
    def upcoming(i):
        """Pinned methods a later step may ask for: those waiting in this layer and the next that construct
        or enumerate, the generic helpers they call and, while calls are still followed, their other helpers."""
        found = []
        for members, deep in (((i, *queue), distance < max_depth),
                              (sorted(next_layer - examined), distance + 1 < max_depth)):
            for j in members:
                if j in examined or j not in methods or methods[j][0] not in owners or methods[j][1] not in COMPLETE:
                    continue
                examined.add(j)
                try:
                    known = helper_facts(j)
                    wanted = {j} if known[3] or known[6] else set()
                    wanted.update(site[0] for site in known[3])
                    if deep:
                        wanted.update(h for h in known[0] or () if h in methods and methods[h][0] in owners
                                      and any(helper_facts(h)[3:5]))
                    found.extend(h for h in sorted(wanted) if h in methods and methods[h][0] in owners and factory_pin(h))
                except (ValueError, OSError):
                    # Evidence that cannot be opened is reported by the step that needs it, not by a guess.
                    continue
        return found

    pinned_rows = AheadReads(read_archived, upcoming) if read_archived else None
    def pinned_factory_record(i):
        pin = factory_pin(i)
        if not pin:
            return None
        def reproduces(record):
            return (record['typeIndex'] == pin['typeIndex'] and record['token'] == pin['token']
                    and record['metadataMethodIndex'] == i and all(record[k]==v for k,v in pin['sourceBody'].items())
                    and hashlib.sha256(record['source'].encode()).hexdigest()==pin['fragmentSha256'])
        record = pinned_rows.get(i, reproduces)
        if record and not reproduces(record):
            raise ValueError('Factory dependency differs from its pinned source')
        return record

    def operands(i, part):
        if i not in refreshed_operands:
            reader = root_facts if i in root_ids or i in refreshed_bodies else facts
            old = reader(methods[i][0],i,operands=True)
            if old[part] or not read_archived:
                return old[part]
            # Previously exported fragments can have the same C# body without argument origins.
            record = pinned_factory_record(i)
            refreshed_operands[i] = factory_argument_sites(record) if record else old
        return refreshed_operands[i][part]

    def dictionary_sites(i, *, insertion=False, dispatch_on_this=False):
        if i not in refreshed_collections:
            reader = root_facts if i in root_ids or i in refreshed_bodies else facts
            recorded = reader(methods[i][0], i, collections=True)
            if read_archived and ((insertion and not recorded.writes) or
                    (recorded.has_values and not (recorded.reads or recorded.value_helpers)) or
                    (dispatch_on_this and not recorded.this_dispatch)):
                # Older pins identify the members but omit SSA operands. The same native
                # body and generated C# must reproduce before we accept additional facts.
                record = pinned_factory_record(i)
                if record:
                    recorded = collection_sites(record)
                refreshed_collections[i] = recorded
            return recorded
        return refreshed_collections[i]

    def constructed_sites(i):
        """Insertions of freshly constructed values, for a method that dispatches on a dictionary's values.

        Corpora pinned before this evidence existed record the enumeration but not what was inserted. The method
        is generated again only when its native body and C# text reproduce the pin exactly; otherwise nothing
        is added."""
        recorded = dictionary_sites(i)
        if recorded.constructed or not recorded.reads or not read_archived:
            return recorded
        if i not in refreshed_constructions:
            refreshed_constructions[i] = recorded
            try:
                record = pinned_factory_record(i)
            except ValueError:
                record = None
            if record:
                fresh = collection_sites(record)
                if fresh.reads == recorded.reads:
                    refreshed_constructions[i] = fresh
        return refreshed_constructions[i]

    def library_member(index, owner, name, arity):
        method = resolver.metadata['methods'][index]
        ti = method['declaringType']
        definition = resolver.metadata['types'][ti]
        return (assemblies.get(ti) in ('mscorlib', 'System.Private.CoreLib', 'System.Collections')
                and definition['namespace'] == 'System.Collections.Generic' and definition['name'] == owner
                and definition['declaringIl2CppTypeIndex'] < 0 and method['name'] == name
                and method['flags'] & 0x17 == 6 and method['parameterCount'] == arity)

    def collection_targets(i, proofs, sites, *, follow_helpers):
        def receivers(helper):
            if follow_helpers and methods[helper][0] in owners and helper_facts(helper)[4]:
                return dictionary_sites(helper, dispatch_on_this=True).this_dispatch
            return ()

        def resolve(factories, registration=None):
            return collection_dispatch_targets(factories, sites, lambda h: dictionary_sites(h, insertion=True),
                                               library_member, virtual, registration=registration, receiver_sites=receivers)

        if proofs:
            yield from resolve(proofs)
        if follow_helpers and (sites.reads or sites.value_helpers):
            for helper, at in sites.this_calls:
                if methods[helper][0] not in owners or not helper_calls(helper):
                    continue
                registration = CollectionRegistration(i, helper, at, dictionary_sites(helper))
                if registration.sites.factory_calls:
                    yield from resolve(factory_reader.discover(helper, helper_calls(helper), helper_calls), registration)

    def wrapper_sites(i):
        if i not in factory_sites:
            wrapper = helper_facts(i)
            sites = wrapper[5]
            # Earlier pinned corpora omit the receiver operand's defining instruction.
            # Refresh the exact original wrapper once when a concrete factory was found.
            if not sites and wrapper[4] and read_archived and i not in source_facts:
                record = pinned_factory_record(i)
                if record:
                    sites = factory_dispatch_sites(record,bound_calls(record))
            factory_sites[i] = sites
        return factory_sites[i]

    selected = set(scope['typeIndices'])
    visited = set()
    boundary = []
    initialization_edges = set()
    archived_bodies = {}
    segment_hashes = {seg['sha256'] for seg in source['segments']}
    ordinary_edges = set()
    track_calls = bool(overrides) or refresh_calls or include_archive_calls
    # Start shorter searches later. A shared dependency is first visited with the
    # largest remaining budget, including when reached through a constructor.
    starts = defaultdict(set)
    for i, budget in budgets.items():
        starts[max_depth-budget].add(i)
    layer = set()
    emitted_proofs, emitted_pins = [], {}
    constructor_proofs, constructor_pins = [], {}
    closed_proofs, nested_proofs, refreshed_closed = [], [], {}

    def record_member_sites(i, row):
        if constraint_methods:
            refreshed_closed[i] = closed_operands(row)
        if constraint_methods or include_archive_calls:
            refreshed_call_sites[i] = ordinary_call_sites(row)

    def member_sites(i, *, closed=False):
        refreshed = refreshed_closed if closed else refreshed_call_sites
        if i in refreshed:
            return refreshed[i]
        reader = root_facts if i in root_ids or i in refreshed_bodies else facts
        return reader(methods[i][0], i, closed=True) if closed else reader(methods[i][0], i, call_sites=True)

    constructor_phase = max_depth + 1 + bool(emission) + bool(constraint_methods)
    for distance in range(constructor_phase + bool(emitted)):
        candidates = None
        if emission and distance == max_depth + 1:
            if wrapper_ids - {p.get('wrapper') for p in factory_proofs}:
                raise ValueError('Emitted factory wrapper was not reached from the selected runtime roots')
            catalog_members, member_facts = open_corpus(base, emission['corpus'], source, components=True)
            candidates, emitted_pins = emitted_factory_calls(catalog_members, member_facts, factory_reader,
                                                             wrapper_ids, selected, archived_bodies, visited)
            edge_kind, proofs = 'emitted-factory-constructor', emitted_proofs
        if emitted and distance == constructor_phase:
            caller_catalog, _ = open_corpus(base, emitted['corpus'], source)
            folder = safe(base/emitted['corpus']['path']).parent
            candidates, constructor_pins = emitted_constructor_calls(caller_catalog,folder,caller_ids,selected,
                                                                     assemblies,resolver.metadata['methods'],read_archived)
            edge_kind, proofs = 'emitted-constructor', constructor_proofs
        if candidates is not None:
            grouped = defaultdict(list)
            for proof in candidates:
                grouped[proof['constructor']].append(proof)
            eligible = sorted(i for i in grouped if i in constructors and
                              (methods[i][0] in owners or i in archive_tokens))
            if len(eligible) > 4096 or len(candidates) > 65536:
                raise ValueError('Emitted factory construction evidence exceeds the selection budget')
            for start in range(0,len(eligible),1024):
                batch = eligible[start:start+1024]
                rows = read_archived(batch)
                for i in batch:
                    if i not in rows:
                        continue
                    row = rows[i]
                    ti = methods[i][0]
                    prior = contract_origins.get(i)
                    if (row['metadataMethodIndex'] != i or row['typeIndex'] != ti
                            or row['token'] != resolver.metadata['methods'][i]['token'] or row['segmentSha256'] not in segment_hashes
                            or prior and prior['sourceBody'] and not same_original_body(prior['sourceBody'],row)):
                        raise ValueError(f'Emitted factory constructor differs from its original body: {i}')
                    body = dict(assembly=assemblies[ti],typeIndex=ti,token=row['token'],status=matched_body_status(row),
                                sourceBody={k:row[k] for k in ('functionIndex','segmentSha256','sha256')},
                                fragmentSha256=hashlib.sha256(row['source'].encode()).hexdigest())
                    store = archived_bodies if i in archive_tokens else reached_bodies
                    if store.setdefault(i,body) != body:
                        raise ValueError(f'Emitted factory constructor conflicts with a reached body: {i}')
                    if i not in archive_tokens:
                        methods[i] = (ti,body['status'])
                    source_facts[i] = fragment_facts(row,construction,dispatch)
                    if constraint_methods:
                        record_member_sites(i, row)
                    raw_attempts.add(i)
                    layer.add(i)
                    for proof in grouped.pop(i):
                        if edge_kind == 'emitted-constructor' and (
                                not same_original_body(proof['source'],row)
                                or proof['kind']=='construct-inlined-empty' and body['status']!='matched_original_noop'):
                            raise ValueError(f'Emitted allocation resolves to a different constructor: {i}')
                        proofs.append(proof)
                        initialization_edges.add((proof['caller'],i,edge_kind))
                        selected_builders.add(i)
            for i, proofs in sorted(grouped.items()):
                boundary.append(dict(method=i,reason='unproved-'+edge_kind,
                                     callers=sorted({p['caller'] for p in proofs})))
        if constraint_methods and distance == max_depth + 1 + bool(emission):
            if set(constraint_methods) - visited:
                raise ValueError('Constrained factory method was not reached from the runtime roots')
            contracts = contract_sites(constraint_methods, wrapper_sites, factory_reader)
            if {w for rows in contracts.values() for _, w, _, _ in rows} != set(constraint_methods):
                raise ValueError('Constrained factory lacks a proved construction and interface receiver')
            implementations = set()
            callers = {i for i in visited if methods[i][0] in owners and methods[i][1] in COMPLETE}
            for site, proof in closed_targets(callers, lambda i: member_sites(i, closed=True), contracts,
                                              factory_reader, virtual, owners):
                closed_proofs.append(proof)
                if len(closed_proofs) > 65536:
                    raise ValueError('Closed generic construction exceeds the selection budget')
                for target, kind in ((proof['constructor'], 'closed-parameter-constructor'),
                                     (proof['implementation'], 'closed-parameter-interface')):
                    use_refreshed(target)
                    layer.add(target)
                    initialization_edges.add((proof['caller'], target, kind))
                selected_builders.add(proof['constructor'])
                implementations.add((proof['implementation'], site))
            for proof in nested_targets(sorted(implementations), member_sites, virtual, methods, owners):
                nested_proofs.append(proof)
                target = proof['implementation']
                use_refreshed(target)
                layer.add(target)
                initialization_edges.add((proof['caller'], target, 'nested-interface-call'))
        layer.update(starts[distance])
        queue = deque(sorted(layer))
        next_layer, pending = set(), set()
        while queue or pending:
            if not queue:
                # Lower each reached incomplete method once. Its newly proven edges
                # re-enter the same traversal, with the caller's remaining depth.
                if len(raw_attempts) + len(pending) > REFRESH_BUDGET:
                    raise ValueError('Source dependency refresh budget exceeded')
                ids = sorted(pending)[:1024]
                pending.difference_update(ids)
                fragments = read_archived(ids)
                raw_attempts.update(ids)
                for i in ids:
                    row = fragments.get(i)
                    ti = methods[i][0]
                    if i in empty_constructor_pins and not row:
                        continue
                    candidate = ordinary_candidates.get(i)
                    expected = refreshed_bodies.get(i) if candidate else None
                    if candidate and i in root_ids and 'rootCorpus' in selection:
                        expected = root_bodies[str(i)]
                    if not row and i not in archive_tokens and not expected and i not in root_ids:
                        continue
                    if not row and not expected and i not in root_ids:
                        builders = {caller for caller, built, _ in initialization_edges if built == i}
                        if builders and builders <= archived_bodies.keys():
                            # Archived members are generated as far as they can be. A class only they
                            # construct is reported when its constructor cannot be generated, not required.
                            unbuilt_initializers[i] = sorted(builders)
                            continue
                    token = candidate['token'] if candidate else (archive_tokens.get(i) or archive_dispatch_tokens.get(i)
                                                                 or archive_call_tokens.get(i) or initializer_tokens.get(i))
                    if (not row or row['metadataMethodIndex'] != i or row['typeIndex'] != ti or
                            row['token'] != token or row['segmentSha256'] not in segment_hashes):
                        raise ValueError(f'Method {i} lacks a complete matching source body')
                    body = dict(assembly=assemblies[ti],typeIndex=ti,token=row['token'],
                        status=matched_body_status(row),sourceBody={k:row[k] for k in ('functionIndex','segmentSha256','sha256')},
                        fragmentSha256=hashlib.sha256(row['source'].encode()).hexdigest())
                    if i in empty_constructor_pins:
                        if body != empty_constructor_pins[i]:
                            raise ValueError(f'Refreshed empty constructor differs from the pinned body: {i}')
                        if not row.get('baseConstructor'):
                            continue
                    if candidate:
                        previous = candidate['sourceBody']
                        if (previous and any(previous.get(k) != row[k] for k in ('sha256','segmentSha256'))
                                or expected and expected != body):
                            raise ValueError(f'Refreshed method {i} differs from the pinned source')
                        if i in root_ids:
                            root_bodies[str(i)] = body
                    if i in archive_tokens or i in archive_dispatch_tokens or i in archive_call_tokens:
                        archived_bodies[i] = body
                    else:
                        reached_bodies[i] = body
                        methods[i] = (ti,body['status'])
                    source_facts[i] = fragment_facts(row, construction, dispatch)
                    record_member_sites(i, row)
                    if factories and dispatch:
                        refreshed_operands[i] = factory_argument_sites(row)
                        refreshed_collections[i] = collection_sites(row)
                queue.extend(ids)
            i = queue.popleft()
            if i in visited:
                continue
            if i not in methods:
                raise ValueError(f'Unknown runtime dependency method: {i}')
            if i in previous_ordinary and i not in reached_bodies:
                use_refreshed(i)
            ti, status = methods[i]
            if i not in raw_attempts and i in initializer_tokens and i in constructors and status=='matched_original_noop':
                # Previous corpora can prove the empty body without recording the
                # implicit base call. Refresh only reached constructors missing that edge.
                reader = root_facts if i in root_ids or i in reached_bodies else facts
                if not constructors.intersection(reader(ti,i)[0] or ()):
                    empty_constructor_pins[i] = root_bodies.get(str(i),reached_bodies.get(i,contract_origins[i]))
            if i not in raw_attempts and (i in archive_tokens or i in archive_dispatch_tokens or i in archive_call_tokens or i in ordinary_candidates or
                    i in initializer_tokens and status not in COMPLETE or i in empty_constructor_pins):
                contract_pin=root_bodies.get(str(i),refreshed_bodies.get(i))
                if contract_pin and contract_pin['status'] in ('runtime_delegate','reviewed_body') and i in contract_origins:
                    # These bodies are established by the owner/review stage, outside the instruction lowerer.
                    delegate=root_facts(ti,i,delegate=True) if contract_pin['status']=='runtime_delegate' else None
                    check_contract_body(i,contract_origins[i],contract_pin,segment_hashes,delegate,reviews.get(i))
                    reached_bodies[i]=contract_pin
                    methods[i]=(ti,contract_pin['status'])
                    status=contract_pin['status']
                    contract_methods.add(i)
                else:
                    pending.add(i)
                    continue
            visited.add(i)
            if instantiated_dispatch:
                instantiate(i)
            if i in archived_bodies:
                status = archived_bodies[i]['status']
            elif ti in owners:
                selected.update(families[owners[ti]])
            else:
                entry = dict(method=i, reason='outside-selected-assemblies-or-no-owner')
                if i in unbuilt_initializers:
                    entry = dict(method=i, reason='archived-initializer-unrecovered', callers=unbuilt_initializers[i])
                if initialization:
                    entry.update(typeIndex=ti, sourceStatus=status)
                boundary.append(entry)
                continue
            required = {}
            if initialization and i in constructors and ti in initializers:
                required[initializers[ti]] = 'constructed-type-initializer'
            if status not in COMPLETE:
                boundary.append(dict(method=i, reason=status))
            else:
                calls, arguments, initialized_types, generic_calls, virtual_sites, _, enumerates = source_facts[i] if i in source_facts else (root_facts if i in root_ids or i in reached_bodies else facts)(ti,i)
                for ti_arg in arguments:
                    if ti_arg in owners:
                        selected.update(families[owners[ti_arg]])
                if initialization:
                    for target in constructors.intersection(calls or ()):
                        required[target] = 'constructor'
                    for owner in initialized_types:
                        if owner in initializers:
                            required[initializers[owner]] = 'source-class-initialization'
                if follow_dispatch or i in dispatch_roots:
                    for site in virtual_sites:
                        declaration = site[0]
                        if methods[declaration][0] not in owners:
                            if (instantiated_dispatch and methods[declaration][0] in archived_owners
                                    and tuple(site) not in archived_sites):
                                archived_sites[tuple(site)] = i
                                for receiver in sorted(generated_types):
                                    instantiated_targets(i, tuple(site), receiver)
                            continue
                        if instantiated_dispatch and tuple(site) not in dispatched_sites:
                            dispatched_sites[tuple(site)] = i
                            for receiver in sorted(instantiated_types):
                                instantiated_targets(i, tuple(site), receiver)
                        targets=list(virtual.implementations(site))
                        if not targets:
                            boundary.append(dict(method=i,reason='no-proved-virtual-receiver',declaration=declaration,slot=site[2]))
                        for edge in targets:
                            target = edge['implementation']
                            virtual_edges.append(dict(caller=i,**edge))
                            use_refreshed(target)
                            required[target]='virtual-dispatch'
                if factory_reader:
                    if read_archived and include_archive_calls:
                        read_wrappers(generic_calls, ordinary_archive_members.keys() - source_facts.keys(), wrapper_facts,
                                      read_archived, lambda w, row: row['metadataMethodIndex'] == w
                                      and row['typeIndex'] == methods[w][0] and row['token'] == ordinary_archive_members[w]
                                      and row['segmentSha256'] in segment_hashes,
                                      lambda row: fragment_facts(row, construction, dispatch))
                    proofs = factory_reader.discover(i,generic_calls,helper_calls)
                    for proof in proofs:
                        if 'factoryMethod' in proof:
                            factory_proofs.append(proof)
                            if 'wrapper' in proof:
                                wrapper = proof['wrapper']
                                use_refreshed(wrapper)
                                if follow_dispatch or wrapper in dispatch_roots:
                                    for edge in factory_reader.dispatch_targets(proof,wrapper_sites(wrapper),virtual,owners):
                                        factory_dispatch.append(edge)
                                        target=edge['implementation']
                                        if (include_archive_dispatch and methods[target][0] in archived_owners
                                                and target not in archive_dispatch_tokens):
                                            archive_dispatch_tokens[target]=resolver.metadata['methods'][target]['token']
                                            # An earlier unrelated call can reach the archive boundary before the concrete factory.
                                            visited.discard(target)
                                        use_refreshed(target)
                                        required[target] = 'factory-interface-dispatch'
                            required[proof['constructor']] = 'activator-constructor'
                        else:
                            component_proofs.append(proof)
                            required[proof['constructor']] = 'unity-add-component'
                    if follow_dispatch and factories and enumerates:
                        for edge in collection_targets(i, proofs, dictionary_sites(i), follow_helpers=distance < max_depth):
                            if methods[edge['declaration']][0] not in owners:
                                continue
                            collection_dispatch.append(edge)
                            target = edge['implementation']
                            if include_archive_dispatch and methods[target][0] in archived_owners and target not in archive_dispatch_tokens:
                                archive_dispatch_tokens[target] = resolver.metadata['methods'][target]['token']
                                visited.discard(target)
                            use_refreshed(target)
                            required[target] = 'factory-collection-dispatch'
                    if follow_dispatch and enumerates:
                        for edge in constructed_collection_targets(i, constructed_sites(i), library_member, virtual):
                            if methods[edge['declaration']][0] not in owners:
                                continue
                            constructed_dispatch.append(edge)
                            target = edge['implementation']
                            if include_archive_dispatch and methods[target][0] in archived_owners and target not in archive_dispatch_tokens:
                                archive_dispatch_tokens[target] = resolver.metadata['methods'][target]['token']
                                visited.discard(target)
                            use_refreshed(target)
                            required[target] = 'constructed-collection-dispatch'
                    if follow_dispatch and distance < max_depth and any('factoryMethod' in p and 'wrapperMethodSpec' in p for p in proofs):
                        helpers = {h for h in calls or () if methods[h][0] in owners and
                                   resolver.metadata['methods'][h]['parameterCount'] and helper_facts(h)[4]}
                        if helpers:
                            for edge in forwarded_factory_targets(proofs,operands(i,0),helpers,lambda h:operands(h,1),virtual):
                                if methods[edge['declaration']][0] not in owners:
                                    continue
                                argument_dispatch.append(edge)
                                target = edge['implementation']
                                if include_archive_dispatch and methods[target][0] in archived_owners and target not in archive_dispatch_tokens:
                                    archive_dispatch_tokens[target] = resolver.metadata['methods'][target]['token']
                                    visited.discard(target)
                                use_refreshed(target)
                                # This is a dispatch at the helper's depth, including when another root visited it first.
                                initialization_edges.add((edge['helper'],target,'factory-argument-dispatch'))
                                next_layer.add(target)
                if calls is None:
                    boundary.append(dict(method=i, reason='no-fragment-edges'))
                else:
                    ordinary = calls - required.keys()
                    targets = ordinary_archive_members.keys() & ordinary
                    local = {j for j in targets if methods[j][0] == ti} if same_type_calls and i in archived_bodies else set()
                    eligible = targets if distance < max_depth else local
                    if eligible:
                        reader = root_facts if i in root_ids or i in reached_bodies else facts
                        sites = refreshed_call_sites[i] if i in refreshed_call_sites else reader(ti, i, call_sites=True)
                        for target, instruction, kind in sites:
                            if target not in eligible:
                                continue
                            archive_call_sites.add((i, target, instruction, kind))
                            if target not in archive_call_tokens:
                                archive_call_tokens[target] = ordinary_archive_members[target]
                                if target not in archived_bodies:
                                    visited.discard(target)
                            if target in local:
                                ordinary_edges.add((i,target))
                                required[target] = 'same-type-archived-call'
                        ordinary = ordinary - required.keys()
                    if distance < max_depth:
                        next_layer.update(ordinary)
                        if track_calls:
                            ordinary_edges.update((i,j) for j in ordinary)
                    elif ordinary:
                        boundary.append(dict(method=i, reason='call-depth', callees=sorted(ordinary)))
            for callee, kind in sorted(required.items(), reverse=True):
                initialization_edges.add((i, callee, kind))
                queue.appendleft(callee)
                if instantiated_dispatch and callee in archive_tokens and i not in archived_bodies:
                    selected_builders.add(callee)
                    instantiate(callee)
        layer = next_layer
    if check_bases:
        callers = {i for i in visited & constructors if methods[i][1] in COMPLETE or i in archived_bodies}
        eligible = {i for i in constructors if i in archive_tokens or methods[i][0] in owners
                    and (methods[i][1] not in COMPLETE or methods[i][1] == 'matched_original_noop')}
        chains = implicit_base_chains(resolver,callers,eligible,assemblies)
        edges, bases = empty_base_bodies(chains,resolver,assemblies,segment_hashes,contract_origins,read_archived)
        for caller, target in sorted(edges):
            ti = methods[target][0]
            body = bases[target]
            pins = archived_bodies if target in archive_tokens else reached_bodies
            if pins.setdefault(target,body) != body or root_bodies.get(str(target),body) != body:
                raise ValueError(f'Implicit base constructor differs from the reached body: {target}')
            methods[target] = (ti,body['status'])
            visited.add(target)
            if ti in owners:
                selected.update(families[owners[ti]])
            initialization_edges.add((caller,target,'implicit-empty-base-constructor'))
    inherited = []
    if base_types:
        # An instance of a selected type runs its base constructors and inherits their members; a base class
        # left as a declaration stand-in makes every construction fail. Follow the class chain of each
        # selected type through the owners of the selected assemblies.
        definitions = resolver.metadata['types']
        pending = sorted(selected)
        while pending:
            ti = pending.pop()
            parent = definitions[ti]['parentTypeIndex'] if 0 <= ti < len(definitions) else -1
            if parent < 0:
                continue
            registered = resolver.registered_type(parent)
            base = (registered.get('definition') or registered).get('typeDefinitionIndex')
            if base is None or base in selected or base not in owners:
                continue
            family = families[owners[base]]
            inherited.append(dict(typeIndex=base, derivedTypeIndex=ti))
            pending.extend(sorted(family - selected))
            selected.update(family)
    for entry in boundary:
        if 'callees' in entry:
            entry['callees'] = sorted(set(entry['callees']) - visited)
    boundary = [entry for entry in boundary if entry.get('callees', True) and not
                (entry['reason']=='outside-selected-assemblies-or-no-owner' and entry['method'] in archived_bodies)]
    if argument_dispatch or collection_dispatch or constructed_dispatch:
        bound = {(e['helper'],e['declaration'],e['slot']) for e in argument_dispatch}
        bound.update((e.get('receiverHelper',e['caller']),e['declaration'],e['slot']) for e in (*collection_dispatch,*constructed_dispatch))
        boundary = [e for e in boundary if e['reason']!='no-proved-virtual-receiver'
                    or (e['method'],e['declaration'],e['slot']) not in bound]
    added = sorted(selected-set(scope['typeIndices']))
    audit = dict(corpusSha256=pin['sha256'], rootMethods=roots, rootBodies=root_bodies, callDepth=depth,
                 visitedMethods=sorted(visited), addedTypeIndices=added, boundary=boundary)
    if base_types:
        audit['inheritedBaseTypes'] = sorted(inherited, key=lambda row: (row['typeIndex'], row['derivedTypeIndex']))
    if 'rootCorpus' in selection:
        audit['rootCorpusSha256'] = selection['rootCorpus']['sha256']
    if delta:
        audit['newlyCompleteCallers'] = dict(baselineCorpusSha256=delta['baselineCorpus']['sha256'],
                                              callDepth=delta['callDepth'], methods=derived)
    if dispatch:
        audit.update(virtualDispatchRoots=dispatch_roots,virtualDispatchTargets=virtual_edges)
    if follow_dispatch:
        audit['includeVirtualDispatchDependencies'] = True
    if components:
        audit['componentConstructors'] = component_proofs
    if factories:
        audit['activatorConstructors'] = factory_proofs
        if emission:
            audit['emittedFactoryCorpusSha256'] = emission['corpus']['sha256']
            audit['emittedFactoryConstructors'] = emitted_proofs
            audit['emittedFactoryCallerBodies'] = {str(i):p for i,p in sorted(emitted_pins.items())}
        if factory_dispatch:
            audit['factoryDispatchTargets'] = factory_dispatch
        if argument_dispatch:
            audit['factoryArgumentDispatchTargets'] = argument_dispatch
        if collection_dispatch:
            audit['factoryCollectionDispatchTargets'] = collection_dispatch
    if constructed_dispatch:
        audit['constructedCollectionDispatchTargets'] = constructed_dispatch
    if instantiated_dispatch:
        audit['instantiatedDispatchTargets'] = sorted(instantiated_edges, key=lambda e: (e['receiverTypeIndex'], e['declaration']))
    if emitted:
        audit['emittedConstructorCorpusSha256'] = emitted['corpus']['sha256']
        audit['emittedConstructorCallerBodies'] = {str(i):v for i,v in sorted(constructor_pins.items())}
        audit['emittedConstructorSites'] = constructor_proofs
    if constraint_methods:
        audit['constrainedFactoryMethods'] = sorted(constraint_methods)
        audit['closedParameterDependencies'] = closed_proofs
        audit['nestedInterfaceCalls'] = nested_proofs
    if refresh:
        audit['refreshedInitializerMethods'] = sorted(source_facts.keys() & initializer_tokens.keys())
    if contract_methods:
        audit['runtimeContractMethods']=sorted(contract_methods)
    if refresh_calls:
        audit['refreshedOrdinaryMethods'] = sorted(source_facts.keys() & ordinary_candidates.keys())
    initializer_ids = set()
    if initialization:
        audit['initializationEdges'] = [dict(caller=i, callee=j, kind=k) for i,j,k in sorted(initialization_edges)]
        initializer_ids = {j for _,j,_ in initialization_edges if methods[j][0] in owners and methods[j][1] in COMPLETE}
    ordinary_ids = {j for _,j in ordinary_edges if methods[j][0] in owners and methods[j][1] in COMPLETE}
    if initialization or track_calls:
        required_ids = initializer_ids | ordinary_ids
        bodies = {}
        with catalog('methods.jsonl').open() as stream:
            for line in stream:
                row = json.loads(line)
                if row['metadataMethodIndex'] in required_ids:
                    i = row['metadataMethodIndex']
                    original = body_pin(row)
                    if i in previous_ordinary and i in reached_bodies:
                        latest = reached_bodies[i]
                        if (any(latest[k] != original[k] for k in ('assembly','typeIndex','token','status'))
                                or not latest['sourceBody'] or not original['sourceBody']
                                or original['sourceBody'].get('functionIndex') is not None
                                and original['sourceBody']['functionIndex'] != latest['sourceBody'].get('functionIndex')
                                or any(not original['sourceBody'].get(k) or original['sourceBody'][k] != latest['sourceBody'].get(k)
                                       for k in ('sha256','segmentSha256'))):
                            raise ValueError(f'Reached ordinary method {i} differs from the pinned original')
                    bodies[str(i)] = root_bodies.get(str(i),reached_bodies.get(i,original))
        if initialization:
            audit['initializationBodies'] = {str(i):bodies[str(i)] for i in sorted(initializer_ids)}
            audit['initializationBodies'].update({str(i):row for i,row in archived_bodies.items() if i in archive_tokens})
        if overrides:
            audit['rootCallDepths'] = overrides
        if track_calls:
            audit['ordinaryCallEdges'] = [dict(caller=i, callee=j, callerAssembly=assemblies[methods[i][0]],
                                               calleeAssembly=assemblies[methods[j][0]]) for i,j in sorted(ordinary_edges)]
            audit['ordinaryCallBodies'] = {str(i):bodies[str(i)] for i in sorted(ordinary_ids)}
    expanded = dict(scope, typeIndices=sorted(selected))
    if include_archived:
        audit['archivedInitializerMethods'] = sorted(archived_bodies.keys() & archive_tokens.keys())
        if audit['archivedInitializerMethods']:
            expanded['archivedInitializerMethods'] = audit['archivedInitializerMethods']
    if include_archive_dispatch:
        ids=archived_bodies.keys() & archive_dispatch_tokens.keys()
        audit['archivedDispatchBodies']={str(i):archived_bodies[i] for i in sorted(ids)}
        bindings={}
        for e in (*factory_dispatch,*argument_dispatch,*collection_dispatch,*constructed_dispatch,*instantiated_edges):
            if e['implementation'] in ids:
                pin={k:e[k] for k in ('receiverTypeIndex','declaration','kind','slot','vtableSlot','implementation','methodSpecIndex') if k in e}
                key=e['receiverTypeIndex'],e['declaration']
                if bindings.setdefault(key,pin)!=pin:
                    raise ValueError('Different implementations of a single archived dispatch slot')
        if bindings:
            expanded['archivedDispatchBindings']=[bindings[k] for k in sorted(bindings)]
    if include_archive_calls:
        ids = archived_bodies.keys() & archive_call_tokens.keys()
        audit['archivedOrdinaryCallBodies'] = {str(i):archived_bodies[i] for i in sorted(ids)}
        bindings = [dict(caller=i, callee=j, instruction=at, kind=kind)
                    for i,j,at,kind in sorted(archive_call_sites) if j in ids]
        if bindings:
            expanded['archivedOrdinaryCallBindings'] = bindings
    return expanded, audit
