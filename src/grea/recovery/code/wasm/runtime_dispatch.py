"""Read original v29 method slots for the concrete receivers in a scoped assembly replay."""
import struct
from typing import NamedTuple

from .component_constructors import bound_calls
from .unity_method_overlay import pinned
from .wasm_code_sources import _metadata_v29
from .wasm_memory_image import enable_initial_memory
from .wasm_metadata import DataImage, Resolver


def source_resolver(base, source):
    segments = source['segments']
    if ((base/source['metadata']['path']).stat().st_size > 128*1024**2 or not 1 <= len(segments) <= 8
            or sum((base/s['path']).stat().st_size for s in segments) > 256*1024**2):
        raise ValueError('Runtime metadata or source segments exceed bounds')
    raw = pinned(base/source['metadata']['path'], source['metadata']['sha256'])
    image = DataImage()
    for segment in segments:
        image.add(pinned(base/segment['path'], segment['sha256']))
    enable_initial_memory(image, base, source)
    return Resolver(image, _metadata_v29(raw), source['metadataRegistrationAddress'], raw, cache_types=True)


def ordinary_call_sites(fragment):
    """Original instructions that call a managed declaration or construct a delegate to it."""
    dependencies = set(fragment.get('dependenciesNotClaimedRestored', ()))
    sites = set()
    for op in fragment.get('stateIR', {}).get('operations', ()):
        method = op.get('metadataMethodIndex')
        instruction = op.get('instruction')
        if type(instruction) is not int or instruction < 0 or method not in dependencies:
            continue
        if op['kind'] == 'delegate-target':
            sites.add((method, instruction, 'delegate-target'))
        elif op['kind'] == 'call' and isinstance(op.get('source'), dict) and op['source'].get('token'):
            kind = 'virtual-declaration' if op['source'].get('dispatch') in ('virtual','interface') else 'call'
            sites.add((method, instruction, kind))
    return sites


def dispatch_sites(fragment):
    sites = set()
    for op in fragment.get('stateIR', {}).get('operations', ()):
        src = op.get('source')
        if op['kind']=='call' and isinstance(src,dict) and src.get('dispatch') in ('interface','virtual'):
            sites.add((op['metadataMethodIndex'], src['dispatch'], src['slot'], src['token']))
    return sorted(sites)


def factory_argument_sites(fragment):
    """Join ordinary reference arguments to their producing MethodSpec and record parameter receivers."""
    calls = {}
    for op in fragment.get('stateIR',{}).get('operations',()):
        if op['kind']=='call' and type(op.get('instruction')) is int and isinstance(op.get('source'),dict):
            calls.setdefault(op['instruction'],[]).append(op)
    transfers, receivers = set(), set()
    for at, candidates in calls.items():
        if len(candidates)!=1:
            continue
        call, = candidates
        source = call['source']
        method = call['metadataMethodIndex']
        if source.get('dispatch') in ('interface','virtual'):
            parameter = call.get('receiverParameterIndex')
            if type(parameter) is int and parameter>=0:
                receivers.add((parameter,at,(method,source['dispatch'],source['slot'],source['token'])))
            continue
        for origin in call.get('referenceArguments',()):
            produced, parameter, ti = (origin.get(k) for k in ('producerInstruction','parameterIndex','typeIndex'))
            if (not all(type(v) is int and v>=0 for v in (produced,parameter,ti)) or
                    produced>=at or len(calls.get(produced,()))!=1):
                continue
            producer, = calls[produced]
            bindings = bound_calls(fragment,operations=(producer,))
            if (len(bindings)==1 and type(bindings[0][1]) is int
                    and producer['source'].get('methodSpecIndex')==bindings[0][1] and 'dispatch' not in producer['source']):
                wrapper, spec, _ = bindings[0]
                transfers.add((wrapper,spec,ti,method,parameter,produced,at))
    return sorted(transfers), sorted(receivers)


def forwarded_factory_targets(proofs, transfers, helpers, receiver_sites, virtual):
    """An ordinary helper receives the same reference later used for its original virtual slot."""
    factories = {(p['wrapper'],p['wrapperMethodSpec'],p['typeIndex']):p for p in proofs
                 if 'wrapperMethodSpec' in p and 'factoryMethod' in p}
    for wrapper,spec,ti,helper,parameter,produced,passed in transfers:
        proof = factories.get((wrapper,spec,ti))
        if proof is None or helper not in helpers:
            continue
        for target_parameter,dispatched,site in receiver_sites(helper):
            if target_parameter!=parameter:
                continue
            for target in virtual.implementations(site,receiver=ti):
                yield dict(target,caller=proof['caller'],wrapper=wrapper,wrapperMethodSpec=spec,
                           factoryMethod=proof['factoryMethod'],factoryMethodSpec=proof['factoryMethodSpec'],
                           helper=helper,parameterIndex=parameter,producerInstruction=produced,
                           argumentInstruction=passed,dispatchInstruction=dispatched)


def factory_dispatch_sites(fragment, bound):
    """Collect constrained calls consuming a particular proved generic factory result."""
    operations = fragment.get('stateIR', {}).get('operations', ())
    calls = {}
    for op in operations:
        if op['kind'] == 'call' and type(op.get('instruction')) is int:
            calls.setdefault(op['instruction'], []).append(op)
    proved = {(m, spec) for m, spec, _ in bound if spec is not None}
    sites = set()
    for op in operations:
        at = op.get('instruction')
        if op['kind'] != 'constrained-interface-receiver' or type(at) is not int or len(calls.get(at, ())) != 1:
            continue
        # The receiver is one call result, or a local that several definitions reach: each reaching
        # call result can be the receiver, so each proved factory among them contributes its own site.
        results = op.get('receiverReachingResultInstructions', [op.get('receiverResultInstruction')])
        call, = calls[at]
        src = call.get('source')
        if (not isinstance(src,dict) or src.get('dispatch') != 'interface'
                or call['metadataMethodIndex'] != op['metadataMethodIndex']):
            continue
        for result in results:
            if type(result) is not int or not 0 <= result < at or len(calls.get(result, ())) != 1:
                continue
            producer, = calls[result]
            origin = producer.get('source')
            if not isinstance(origin,dict):
                continue
            method, spec = producer['metadataMethodIndex'], origin.get('methodSpecIndex')
            if (method,spec) not in proved:
                continue
            origins = [addr for m, s, addr in bound_calls(fragment,operations=(producer,)) if (m,s)==(method,spec)]
            if len(origins) == 1:
                site = (call['metadataMethodIndex'], 'interface', src['slot'], src['token'])
                sites.add((method, spec, op['receiverIdentity'], op['interfaceTypeIndex'], result, at, site, origins[0]))
    return sorted(sites)


class CollectionSites(NamedTuple):
    has_values: bool = False
    factory_calls: tuple = ()
    writes: tuple = ()
    reads: tuple = ()
    this_calls: tuple = ()
    value_helpers: tuple = ()
    this_dispatch: tuple = ()
    constructed: tuple = ()


class CollectionRegistration(NamedTuple):
    caller: int
    method: int
    instruction: int
    sites: CollectionSites


def collection_sites(fragment):
    """Connect this-field insertions, enumeration and virtual receivers to unique SSA producers."""
    operations = fragment.get('stateIR', {}).get('operations', ())
    by_site = {}
    for op in operations:
        if op['kind'] in ('call', 'enumerator-begin', 'enumerator-current') and type(op.get('instruction')) is int:
            by_site.setdefault(op['instruction'], []).append(op)
    unique = {at: rows[0] for at, rows in by_site.items() if len(rows) == 1}
    calls, writes, reads = [], [], []
    this_calls, value_helpers, this_dispatch = [], [], []
    constructed = []
    has_values = any(op['kind'] == 'enumerator-current' and op.get('member') == 'Current.@Value' for op in operations)
    for at, call in unique.items():
        if call['kind'] != 'call':
            continue
        source = call.get('source', {})
        if not isinstance(source, dict):
            continue
        method = call['metadataMethodIndex']
        dispatch = source.get('dispatch')
        site = (method, dispatch, source['slot'], source['token']) if dispatch in ('interface', 'virtual') else None
        if call.get('receiverIsThis') is True:
            if site:
                this_dispatch.append((at, site))
            elif 'dispatch' not in source:
                if 'methodSpecIndex' in source:
                    calls.extend((m, spec, at) for m, spec, _ in bound_calls(fragment, operations=(call,)) if spec is not None)
                else:
                    this_calls.append((method, at))
        written = call.get('valueProducerInstruction')
        field = call.get('dictionaryField')
        if type(written) is int and type(field) is int and 0 <= written < at and 'dispatch' not in source:
            producer = unique.get(written, {})
            if producer.get('kind') == 'call' and 'dispatch' not in producer.get('source', {}):
                for m, spec, _ in bound_calls(fragment, operations=(producer,)):
                    if spec is not None:
                        writes.append((m, spec, field, call['metadataMethodIndex'], written, at))
        built = call.get('valueConstructInstruction')
        built_type = call.get('valueTypeIndex')
        if (type(built) is int and type(built_type) is int and type(field) is int and 0 <= built < at
                and 'dispatch' not in source):
            # `this.field.Add(key, new T(..))`: the inserted value's exact class is the constructed one.
            constructed.append((field, method, built_type, built, at))
        current_at = call.get('receiverResultInstruction')
        if type(current_at) is not int or not 0 <= current_at < at:
            continue
        current = unique.get(current_at, {})
        begin_at = current.get('enumeratorInstruction')
        if (current.get('kind') != 'enumerator-current' or current.get('member') != 'Current.@Value'
                or type(begin_at) is not int or not 0 <= begin_at < current_at):
            continue
        begin = unique.get(begin_at, {})
        if begin.get('kind') != 'enumerator-begin' or type(begin.get('dictionaryField')) is not int:
            continue
        enumerator = begin['source']['metadataMethodIndex']
        getter = current['source'].get('member', {}).get('metadataMethodIndex')
        if type(getter) is int:
            origin = (begin['dictionaryField'], enumerator, getter, begin_at, current_at, at)
            if site:
                reads.append((*origin, site))
            elif 'dispatch' not in source and 'methodSpecIndex' not in source:
                value_helpers.append((*origin, method))
    return CollectionSites(has_values, tuple(calls), tuple(writes), tuple(reads), tuple(this_calls),
                           tuple(value_helpers), tuple(this_dispatch), tuple(constructed))


def constructed_collection_targets(caller, sites, member, virtual):
    """Implementations reached by dispatching on the values of a dictionary that one method fills and enumerates.

    `this.field.Add(key, new T(..))` earlier in the method, then `foreach (.. in this.field) pair.Value.M()`:
    the receiver is one of the constructed classes, whose implementation of the dispatched slot is known."""
    for field, add, type_index, built, stored in sites.constructed:
        if not member(add, 'Dictionary`2', 'Add', 2):
            continue
        for container, enumerator, getter, begin, read, dispatched, site in sites.reads:
            if (container != field or stored >= begin or not member(enumerator, 'Dictionary`2', 'GetEnumerator', 0)
                    or not member(getter, 'KeyValuePair`2', 'get_Value', 0)):
                continue
            for target in virtual.implementations(site, receiver=type_index):
                yield dict(target, caller=caller, fieldIndex=field, insertMethod=add, constructInstruction=built,
                           insertInstruction=stored, enumeratorInstruction=begin, valueInstruction=read,
                           dispatchInstruction=dispatched)


def collection_dispatch_targets(proofs, caller, wrappers, member, virtual, *, registration=None, receiver_sites=None):
    """Resolve possible implementations for values inserted by the same receiver's closed factories."""
    if registration and (registration.method, registration.instruction) not in caller.this_calls:
        return
    calls = registration.sites.factory_calls if registration else caller.factory_calls
    reads = [(*read, {}) for read in caller.reads]
    if receiver_sites:
        for field, enumerator, getter, begin, read, passed, helper in caller.value_helpers:
            for dispatched, site in receiver_sites(helper):
                reads.append((field, enumerator, getter, begin, read, dispatched, site,
                              dict(receiverHelper=helper, receiverInstruction=passed)))
    inserted = {}
    for wrapper, spec, at in calls:
        inserted.setdefault((wrapper, spec), []).append(at)
    for proof in proofs:
        if registration and proof['caller'] != registration.method:
            continue
        wrapper = proof.get('wrapper')
        sites = inserted.get((wrapper, proof.get('wrapperMethodSpec')), ())
        if not sites or 'factoryMethod' not in proof:
            continue
        for method, spec, field, add, produced, stored in wrappers(wrapper).writes:
            if (method, spec) != (proof['factoryMethod'], proof['factoryMethodSpec']) or not member(add, 'Dictionary`2', 'Add', 2):
                continue
            for container, enumerator, getter, begin, read, dispatched, site, forwarding in reads:
                if (container != field or not member(enumerator, 'Dictionary`2', 'GetEnumerator', 0)
                        or not member(getter, 'KeyValuePair`2', 'get_Value', 0)):
                    continue
                for registered in sites:
                    registration_at = registration.instruction if registration else registered
                    if registration_at >= begin:
                        continue
                    for target in virtual.implementations(site, receiver=proof['typeIndex']):
                        edge = dict(target, caller=registration.caller if registration else proof['caller'],
                                   wrapper=wrapper, wrapperMethodSpec=proof['wrapperMethodSpec'],
                                   factoryMethod=method, factoryMethodSpec=spec, fieldIndex=field, insertMethod=add,
                                   producerInstruction=produced, insertInstruction=stored, wrapperInstruction=registered,
                                   enumeratorInstruction=begin, valueInstruction=read, dispatchInstruction=dispatched, **forwarding)
                        if registration:
                            edge.update(registrationMethod=registration.method, registrationInstruction=registration_at)
                        yield edge


class RuntimeDispatch:
    def __init__(self, resolver, receivers):
        self.reader = resolver
        self.raw = resolver.raw_metadata
        self.types = resolver.metadata['types']
        self.methods = resolver.metadata['methods']
        self.receivers = sorted(i for i in receivers if not self.types[i]['flags'] & 0xa0
                                and self.types[i]['genericContainerIndex'] < 0)
        self.vtable, self.entries = self.table(17, 4)
        self.offsets, self.pairs = self.table(18, 8)
        self.types_at, count = self.table(19, 88)
        if count != len(self.types):
            raise ValueError('Runtime dispatch TypeDef count differs')

    def table(self, section, width):
        start, size = struct.unpack_from('<II', self.raw, 8+section*8)
        if size % width or start+size > len(self.raw):
            raise ValueError('Invalid runtime dispatch metadata section')
        return start, size//width

    def derives(self, receiver, owner):
        seen = set()
        while receiver != owner:
            if receiver in seen:
                raise ValueError('Cyclic virtual receiver ancestry')
            seen.add(receiver)
            parent = self.types[receiver]['parentTypeIndex']
            if parent < 0:
                return False
            td = self.reader.registered_type(parent)
            receiver = td.get('definition',td).get('typeDefinitionIndex')
            if receiver is None:
                return False
        return True

    def implementations(self, site, *, receiver=None):
        declaration, kind, slot, token = site
        m = self.methods[declaration]
        owner = m['declaringType']
        if (m['token'] != token or m['slot'] != slot or not m['flags'] & 0x40 or m['flags'] & 0x10
                or not 0 <= slot < 65535 or bool(self.types[owner]['flags'] & 0x20) != (kind=='interface')):
            raise ValueError('Virtual call evidence differs from the original declaration')
        # A generic interface needs its closed arguments in addition to its definition.
        if kind=='interface' and self.types[owner]['genericContainerIndex'] >= 0:
            return
        if receiver is not None and (self.types[receiver]['flags'] & 0xa0 or self.types[receiver]['genericContainerIndex'] >= 0):
            return
        for receiver in self.receivers if receiver is None else (receiver,):
            at = self.types_at+88*receiver
            start, interfaces = struct.unpack_from('<ii',self.raw,at+56)
            count, _, pairs = struct.unpack_from('<HHH',self.raw,at+74)
            offset = 0
            if kind=='interface':
                if pairs and (interfaces < 0 or interfaces+pairs > self.pairs):
                    raise ValueError('Interface offsets outside metadata')
                matches = set()
                for n in range(interfaces,interfaces+pairs):
                    type_id, position = struct.unpack_from('<ii',self.raw,self.offsets+8*n)
                    if type_id==self.types[owner]['byvalTypeIndex']:
                        matches.add(position)
                if not matches:
                    continue
                if len(matches)!=1 or min(matches)<0:
                    raise ValueError('Ambiguous interface offset')
                offset = matches.pop()
            elif not self.derives(receiver,owner):
                continue
            if start<0 or start+count>self.entries or offset+slot>=count:
                raise ValueError('Virtual slot outside receiver vtable')
            encoded, = struct.unpack_from('<I',self.raw,self.vtable+4*(start+offset+slot))
            identity = (encoded&0x1ffffffe)>>1
            tag = encoded>>29
            if not encoded&1 or tag not in (3,6):
                continue
            proof = dict(declaration=declaration, receiverTypeIndex=receiver, kind=kind, slot=slot, vtableSlot=offset+slot)
            if tag==6:
                if identity>=self.reader.spec_count:
                    raise ValueError('Virtual MethodSpec outside registration')
                proof['methodSpecIndex']=identity
                identity=self.reader.image.word(self.reader.spec_table+identity*12)
            if identity>=len(self.methods):
                raise ValueError('Virtual MethodDef outside metadata')
            if not self.methods[identity]['flags'] & 0x400:
                yield dict(proof,implementation=identity)
