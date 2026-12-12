"""Bound a forwarded class parameter by its original IL2CPP class and method registrations."""

from collections import defaultdict, deque
from functools import cached_property

from .generic_declarations import method_parameters, type_parameters
from .wasm_generic_facts import arguments_key, closed, reference_representation


class ClassInstantiations:
    def __init__(self, resolver, reference):
        self.resolver = resolver
        self.reference = reference
        self.proofs = {}
        self.owners = {t['genericContainerIndex']:t for t in resolver.metadata['types'] if t['genericContainerIndex'] >= 0}

    @cached_property
    def contexts(self):
        resolver = self.resolver
        image = resolver.image
        count, table = image.words(resolver.registration, 2)
        if not 0 < count <= 1 << 18 or not table:
            raise ValueError('Missing registered generic class instances')
        result = defaultdict(set)
        for entry in image.words(table, count):
            if not entry:
                continue
            definition = image.word(entry)
            if not definition or image.word(definition+4) >> 16 & 255 not in (17,18):
                continue
            result[image.word(definition)].add(image.word(entry+4))
        # MethodSpecs can introduce canonical instances in addition to the class table.
        specs = image.words(resolver.spec_table, 3*resolver.spec_count)
        instances = image.words(resolver.inst_table, resolver.inst_count)
        for method, inst in zip(specs[::3], specs[1::3]):
            if inst == 0xffffffff:
                continue
            if method >= len(resolver.metadata['methods']) or inst >= len(instances):
                raise ValueError('Method specification is outside class registration')
            result[resolver.metadata['methods'][method]['declaringType']].add(instances[inst])
        return result

    @cached_property
    def method_owners(self):
        return {m['genericContainerIndex']:m for m in self.resolver.metadata['methods'] if m['genericContainerIndex']>=0}

    @cached_property
    def method_instances(self):
        resolver=self.resolver
        values=resolver.image.words(resolver.spec_table,3*resolver.spec_count)
        table=resolver.image.words(resolver.inst_table,resolver.inst_count)
        result=defaultdict(set)
        for method,instance in zip(values[::3],values[2::3]):
            if instance==0xffffffff:
                continue
            if method>=len(resolver.metadata['methods']) or instance>=len(table):
                raise ValueError('Method specialization outside original registration')
            result[method].add(table[instance])
        return result

    def closed_variants(self, arguments):
        """Follow correlated substitutions, including cycles with a registered concrete exit."""
        if all(closed(arg) for arg in arguments):
            return [arguments]
        root = arguments_key(arguments)
        pending = deque([(arguments, 0)])
        visited = {root}
        predecessors = defaultdict(set)
        concrete = {}
        edges = 0
        while pending:
            current, depth = pending.popleft()
            key = arguments_key(current)
            for row in self._forwarded(current):
                target = arguments_key(row)
                edges += 1
                if edges > 65536:
                    raise ValueError('Forwarded class registration graph exceeds budget')
                predecessors[target].add(key)
                if target in visited:
                    continue
                visited.add(target)
                if len(visited) > 4096 or depth >= 8:
                    raise ValueError('Too many forwarded class specializations')
                if all(closed(arg) for arg in row):
                    concrete[target] = row
                else:
                    pending.append((row, depth + 1))
        # An unrelated concrete branch must never mask an unresolved cycle.
        proven = set(concrete)
        ends = list(proven)
        while ends:
            sources = predecessors[ends.pop()] - proven
            proven.update(sources)
            ends.extend(sources)
        if visited != proven:
            raise ValueError('Unbounded forwarded class specialization has no concrete instance')
        return list(concrete.values())

    def _forwarded(self, arguments):
        variables = [arg for arg in arguments if not closed(arg)]
        containers = {arg.get('genericContainerIndex') for arg in variables}
        kinds={arg.get('typeKind') for arg in variables}
        if (len(containers) != 1 or len(kinds)!=1 or not kinds<={19,30} or any(arg.get('byRef') or arg.get('pinned')
                                         for arg in variables)):
            raise ValueError('Unresolved generic argument in class specialization')
        container, = containers
        kind,=kinds
        owners=self.method_owners if kind==30 else self.owners
        if container not in owners:
            raise ValueError('Unbounded forwarded generic class specialization')
        owner = owners[container]
        params = (method_parameters if kind==30 else type_parameters)(self.resolver.raw_metadata, owner)
        contexts = (self.method_instances if kind==30 else self.contexts)[owner['index']]
        if not 0 < len(contexts) <= 4096 or any(not 0 <= arg['number'] < len(params)
                or params[arg['number']]['name'] != arg['name'] for arg in variables):
            raise ValueError('Invalid forwarded generic class parameter')
        for address in sorted(contexts):
            args = self.resolver.instance(address, ())
            if len(args) != len(params):
                raise ValueError('Forwarded class argument count differs')
            yield [args[arg['number']] if arg.get('typeKind') == kind else arg for arg in arguments]

    def reference_proof(self, td, path=()):
        if td.get('typeKind') != 19 or td.get('byRef') or td.get('pinned'):
            return None
        key = td['genericContainerIndex'], td['number']
        if key in self.proofs:
            return self.proofs[key]
        if key in path or len(path) >= 8 or key[0] not in self.owners:
            return None
        owner = self.owners[key[0]]
        params = type_parameters(self.resolver.raw_metadata, owner)
        if not 0 <= key[1] < len(params) or params[key[1]]['name'] != td['name']:
            return None
        contexts = self.contexts[owner['index']]
        if not 0 < len(contexts) <= 4096:
            return None
        origins = {}
        concrete = 0
        for address in sorted(contexts):
            args = self.resolver.instance(address, ())
            if len(args) != len(params):
                return None
            arg = args[key[1]]
            if reference_representation(arg, self.reference):
                concrete += 1
                continue
            if (arg.get('typeKind') == 19 and not arg.get('byRef') and not arg.get('pinned')
                    and (arg['genericContainerIndex'],arg['number']) == key):
                continue  # The uninflated template introduces no new value for this parameter.
            upstream = self.reference_proof(arg, (*path, key))
            if not upstream:
                return None
            origins[upstream['typeIndex'],upstream['position']] = upstream
        if not concrete and not origins:
            return None
        proof = dict(typeIndex=owner['index'], typeToken=owner['token'], position=key[1],
                     registeredContexts=len(contexts), referenceContexts=concrete, forwarded=list(origins.values()))
        self.proofs[key] = proof
        return proof
