"""Whole-source role, environment and emission plan, independent of render order.

This is a static contract, not a JavaScript evaluator. Unclosed dependencies and
unlowered initialization remain first-class blockers rather than invented fields.
"""
from collections import Counter, defaultdict

from grea.recovery.io import sha
from grea.recovery.sources.compiled import fail


class ModuleStructure:
    sections = ('functions', 'modules', 'initializations', 'environments')

    def __init__(self, raw, scope):
        self.raw, self.scope = raw, scope
        self.rows = {key: [] for key in self.sections}
        self.seen = {key: set() for key in self.sections}
        self.occurrences = defaultdict(list)
        self.binding_aliases = []

    def accept(self, record):
        section = record.get('section')
        if section not in self.rows or record.get('schemaVersion') != 1 or record.get('sourceExecuted') is not False:
            fail('CODE_STRUCTURE_RECORD', '$', 'Invalid static structure record')
        for original in record.get('rows', []):
            row = dict(original)
            identity = row.get('bindingId' if section == 'environments' else 'id')
            if not isinstance(identity, str) or identity in self.seen[section]:
                fail('CODE_STRUCTURE_IDENTITY', str(identity), 'Duplicate or missing structural identity')
            self.seen[section].add(identity)
            span = row.get('sourceBytes') or {}
            a, b = span.get('start'), span.get('end')
            digest = row.get('declarationSha256' if section == 'environments' else 'sourceSha256')
            if (type(a) is not int or type(b) is not int or not 0 <= a < b <= len(self.raw)
                    or sha(self.raw[a:b]) != digest):
                fail('CODE_STRUCTURE_SOURCE', identity, 'Structural bytes/hash differ from source')
            # Structural statements can span several declarations, including a
            # partially excluded comma chain. Keep the whole evidence record;
            # executable function/field filtering still enforces DraftScope.
            reason = None
            for excluded in self.scope.ranges:
                x, y = excluded['sourceBytes']['start'], excluded['sourceBytes']['end']
                if a >= x and b <= y:
                    reason = excluded['reason']
                    break
                if a < y and b > x:
                    reason = ('container_with_excluded_descendants' if a <= x and b >= y
                              else 'intersects_excluded_source; lowering_blocked')
                    break
            row['scopeDisposition'] = reason or 'included'
            self.rows[section].append(row)

    def emitted(self, identity, path, owner, method, marker=None):
        self.occurrences[identity].append(dict(path=path, owner=owner, method=method, marker=marker))

    def finish(self, function_reports):
        if not self.rows['functions']:
            return None
        by_id = {r['id']: r for r in self.rows['functions']}
        reports = {r['methodId']: r for r in function_reports}
        if set(reports) - set(by_id):
            fail('CODE_STRUCTURE_COVERAGE', '$', 'Emitted function lacks a source role')
        by_binding = {}
        for row in by_id.values():
            for bid in row['bindingIds']:
                by_binding.setdefault(bid, []).append(row['id'])
        pending=list(self.binding_aliases)
        while pending:
            remaining=[]
            for alias in pending:
                target=by_binding.get(alias['targetBindingId'])
                if target is None:remaining.append(alias)
                else:by_binding[alias['bindingId']]=list(target)
            if len(remaining)==len(pending):break
            pending=remaining
        environments = {r['bindingId']: r for r in self.rows['environments']}
        resolved_bindings = set(by_binding) | set(environments)
        edges = defaultdict(set)
        for row in by_id.values():
            sid = row['id']
            references = set(row['captures']) | {c['bindingId'] for c in row['calls'] if c['bindingId']}
            dependencies = sorted({target for bid in references for target in by_binding.get(bid, [])})
            dependencies = sorted(set(dependencies) | {
                environments[bid]['declarationFunctionId'] for bid in row['captures'] if bid in environments
                and environments[bid]['declarationFunctionId'] in by_id
                and environments[bid]['declarationFunctionId'] != sid})
            row['functionDependencies'] = dependencies
            row['environmentBindings'] = [bid for bid in row['captures'] if bid in environments]
            row['unresolvedBindingIds'] = sorted(references - resolved_bindings)
            row['dynamicCalls'] = sum(c['bindingId'] is None or c['member'] is not None for c in row['calls'])
            edges[sid].update(dependencies)
            parent = row.get('lexicalParentFunctionId')
            if parent in by_id:
                edges[parent].add(sid)
            actual = self.occurrences.get(sid, [])
            direct = reports.get(sid)
            canonical = (dict(path=direct['targetPath'], owner=direct['targetClass'], method=direct['targetMethod'],
                              marker=direct.get('targetLocationMarker')) if direct else None)
            row['emission'] = dict(canonical=canonical, occurrences=actual, copies=len(actual),
                status=('excluded' if row['scopeDisposition'] != 'included' else
                        'duplicate_body' if len(actual) > 1 else 'single_definition' if len(actual) == 1 else
                        'flattened_initialization_unverified' if row['flattened'] else 'missing_definition'))
            row['dependencyStatus'] = ('open' if row['freeNames'] or row['unresolvedBindingIds'] or row['dynamicCalls']
                                       or any(by_id[d]['scopeDisposition'] != 'included' for d in dependencies)
                                       else 'lexical_edges_resolved; behavior_not_verified')
        # A host is one recovery unit: constructor, accessors and members. Keep
        # cycles explicit; recursive DFS would overflow on large dependency chains.
        hosts = defaultdict(list)
        for row in by_id.values():
            if row.get('ownerBindingId'):
                hosts[row['ownerBindingId']].append(row['id'])
        for values in hosts.values():
            if len(values) > 1:
                first = values[0]
                for value in values[1:]:
                    edges[first].add(value)
                    edges[value].add(first)
        groups = _components(sorted(by_id), edges)
        group_by_id = {sid: index for index, group in enumerate(groups) for sid in group}
        dependency_groups = []
        for index, group in enumerate(groups):
            deps = sorted({group_by_id[d] for sid in group for d in edges[sid]} - {index})
            dependency_groups.append(dict(id=index, functionIds=group, dependencies=deps,
                openFunctions=[sid for sid in group if by_id[sid]['dependencyStatus'] == 'open'],
                status='planned; not_compiled'))
        included = [r for r in by_id.values() if r['scopeDisposition'] == 'included']
        return dict(schemaVersion=1, kind='javascript-module-recovery-plan', sourceSha256=sha(self.raw),
            sourceExecuted=False, functions=list(by_id.values()), modules=self.rows['modules'],
            environments=list(environments.values()), initializations=self.rows['initializations'],
            bindingAliases=self.binding_aliases,
            dependencyGroups=dependency_groups,
            summary=dict(sourceFunctions=len(by_id), mappedFunctionRecords=len(reports),
                includedFunctions=len(included), roles=dict(Counter(r['role'] for r in included)),
                emissionStatus=dict(Counter(r['emission']['status'] for r in included)),
                emittedBodyOccurrences=sum(r['emission']['copies'] for r in included),
                extraBodyCopies=sum(max(0, r['emission']['copies']-1) for r in included),
                environmentBindings=len(environments), dependencyGroups=len(groups),
                initializations=len(self.rows['initializations'])),
            boundary='Lexical module/role/emission plan only. No source execution, initialization adoption, runtime closure or behavior claim.')


def _components(nodes, edges):
    """Iterative Kosaraju, deterministic O(V+E), also for deep source bundles."""
    reverse = defaultdict(set)
    for source, targets in edges.items():
        for target in targets:
            reverse[target].add(source)
    visited, order = set(), []
    for root in nodes:
        if root in visited:
            continue
        visited.add(root)
        stack = [(root, iter(sorted(edges[root])))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                order.append(node)
                stack.pop()
            elif child not in visited:
                visited.add(child)
                stack.append((child, iter(sorted(edges[child]))))
    visited, groups = set(), []
    for root in reversed(order):
        if root in visited:
            continue
        visited.add(root)
        stack, group = [root], []
        while stack:
            node = stack.pop()
            group.append(node)
            for child in sorted(reverse[node]):
                if child not in visited:
                    visited.add(child)
                    stack.append(child)
        groups.append(sorted(group))
    return sorted(groups, key=lambda group: group[0])
