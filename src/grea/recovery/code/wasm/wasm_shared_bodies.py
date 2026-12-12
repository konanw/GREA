"""Source-bound bodies for reference-shared methods without an open TypeDef slot."""

import re
import struct

from .generic_declarations import method_parameters, type_parameters
from .owner_declarations import method_rows
from .owner_lowering import nested_capture_owner
from .source_signatures import split_arguments
from .wasm_generic_facts import reference_representation
from .wasm_open_context import OpenContext
from .wasm_record_structures import instructions
from .wasm_rgctx_statics import class_lookup_body
from .wasm_state_ir import Value, csharp_type
from .wasm_state_methods import MEMORY, scalar
from .wasm_value_abi import wasm_type


class GenericOwner:
    def __init__(self, t, raw, md, resolver, descriptor, admit_unbounded=False):
        self.row = t
        # Positions whose declaration admits value types. Only the caller's proof that
        # every source instantiation is a reference makes a reference-shared body theirs.
        self.unbounded = []
        self.md = md
        self.resolver = resolver
        self.descriptor = descriptor
        self.params = type_parameters(raw, t)
        name = csharp_type(resolver.name(t['index']))
        if not name or (t['declaringIl2CppTypeIndex'] >= 0 and not nested_capture_owner(t,resolver)) or not self.params:
            raise ValueError('Unsupported declaring generic type')
        self.name = name + '<' + ', '.join(p['name'] for p in self.params) + '>'
        self.arguments = []
        for p in self.params:
            if not re.fullmatch(r'[A-Za-z_]\w*', p['name']) or p['flags'] & 8:
                raise ValueError('Open parameter lacks a reference constraint')
            constraints = [resolver.registered_type(i) for i in p['constraintTypeIndices']]
            if any(c.get('typeKind') != 18 for c in constraints):
                raise ValueError('Unsupported open parameter constraint')
            bases = [
                c['typeDefinitionIndex']
                for c in constraints
                if not md['types'][c['typeDefinitionIndex']]['flags'] & 0x20
            ]
            if not bases and not p['flags'] & 4 and admit_unbounded and len(bases) <= 1:
                self.unbounded.append(p['position'])
            elif len(bases) > 1 or not bases and not p['flags'] & 4:
                raise ValueError('Open parameter lacks a unique reference class bound')
            if (
                bases
                and resolver.name(bases[0]) in ('System.ValueType', 'System.Enum', 'System.Object', 'object')
                and not p['flags'] & 4
            ):
                raise ValueError('Open class constraint also admits value types')
            self.arguments.append(
                dict(
                    identity='class-var:' + str(t['genericContainerIndex']) + ':' + str(p['position']),
                    storage='reference',
                    type=p['name'],
                    typeDefinitionIndex=bases[0] if bases else None,
                )
            )

    def parameter(self, td):
        n = td.get('number', -1)
        if (
            td.get('typeKind') != 19
            or td.get('genericContainerIndex') != self.row['genericContainerIndex']
            or td.get('byRef')
            or td.get('pinned')
            or not 0 <= n < len(self.params)
            or td['name'] != self.params[n]['name']
        ):
            raise ValueError('Class context uses a foreign generic parameter')
        return self.arguments[n]

    def type(self, index):
        td = self.resolver.registered_type(index)
        if td['typeKind'] == 19:
            return self.parameter(td)
        return self.descriptor(index, self.row['index'])

    def parameters_of(self, method, raw, signature):
        parts = split_arguments(signature.split('(',1)[1].rsplit(')',1)[0])
        offset, size = struct.unpack_from('<II',raw,8+10*8)
        start = method['parameterStart']
        if len(parts) != method['parameterCount'] or parts and (start < 0 or (start+len(parts))*12 > size):
            raise ValueError('Shared member parameter range differs from metadata')
        parameters = []
        for n, part in enumerate(parts):
            index = struct.unpack_from('<i',raw,offset+(start+n)*12+8)[0]
            kind = self.resolver.registered_type(index)
            spelling, space, name = part.rpartition(' ')
            if not space or not re.fullmatch(r'@?[A-Za-z_]\w*',name) or kind.get('byRef') or kind.get('pinned'):
                raise ValueError('Unsupported shared member parameter declaration')
            if kind['typeKind'] == 19:
                value = self.parameter(kind)
                if spelling != value['type']:
                    raise ValueError('Shared parameter spelling differs from its declaring type')
            else:
                value = self.descriptor(index,self.row['index'],spelling)
            if value['storage'] not in ('reference','bool','int','uint','float','double','long','ulong'):
                raise ValueError('Unsupported shared parameter ABI')
            parameters.append(dict(value,name=name,sourceParameterName=name))
        return parameters

    def static_fields(self, image, registration, block):
        t = self.row
        count, table = image.words(registration + 40, 2)
        if count != len(self.md['types']) or not table:
            raise ValueError('Invalid static field offset registration')
        ptr = image.word(table + 4 * t['index'])
        fields = self.md['fields'][t['fieldStart'] : t['fieldStart'] + t['fieldCount']]
        if not fields or len(fields) > 64 or not ptr:
            raise ValueError('Shared static fields lack source storage')
        registered = image.words(ptr, len(fields))
        declarations = {
            n: int(at, 16)
            for n, at in re.findall(
                r'^\s*(?:public|private|internal|protected) (?:[^;\n]+ )([\w]+); // 0x([0-9a-fA-F]+)$',
                block,
                re.M,
            )
        }
        layout = {}
        widths = []
        cursor = 0
        offsets = []
        type_table = image.word(registration + 28)
        for i, f in enumerate(fields):
            attrs = image.word(image.word(type_table + 4 * f['typeIndex']) + 4) & 0xFFFF
            if not attrs & 0x10 or attrs & 0x40:
                continue
            if registered[i] != declarations.get(f['name']):
                raise ValueError('Static field declaration and registration disagree')
            desc = self.type(f['typeIndex'])
            if desc.get('storage') not in MEMORY or desc.get('byRef'):
                raise ValueError('Shared static field width is unproved')
            size = 1 << MEMORY[desc['storage']][1]
            cursor = (cursor + size - 1) // size * size
            offsets.append((registered[i], cursor))
            widths.append(size)
            layout[cursor] = dict(
                desc,
                declaringTypeIndex=t['index'],
                sourceFieldVisibility=attrs & 7,
                sourceFieldReadonly=bool(attrs & 0x20),
                target=f['name'],
                metadataFieldIndex=f['index'],
                sourceTypeIndex=f['typeIndex'],
            )
            cursor += size
        if not layout:
            raise ValueError('Shared owner has no supported static fields')
        if any(stated != actual for stated, actual in offsets):
            # Uninflated generic templates can register zero for every field.
            # Only admit distinct widths and natural wasm32 slots. The original
            # load/store at the selected offset must still have that exact width.
            n, table = image.words(registration + 48, 2)
            address = image.word(table + 4 * t['index']) if n == count and table else 0
            if (
                any(stated for stated, _ in offsets)
                or t['flags'] & 0x10
                or not address
                or image.word(address + 8) != 0
                or len(set(widths)) != len(widths)
            ):
                raise ValueError('Shared static offsets are ambiguous')
            return layout, 'zero-sized-template-distinct-widths'
        return layout, 'registered-offsets'


def recover(
    m,
    t,
    *,
    raw,
    md,
    image,
    registration,
    resolver,
    block,
    descriptor,
    compatible,
    entries,
    slots,
    unavailable,
    closed_reference,
    modules,
    module_bytes,
    module_types,
    read_context,
    method_spec,
    runtime_checks,
    frame_zero,
    method_accessible,
    property_of,
    object_body,
    specifications=None,
    forwarded_reference=None,
    methodinfo_live=None,
):
    index, owner = m['index'], t['index']
    ctor = m['name'] == '.ctor' and not m['flags'] & 0x10
    plain_static = bool(m['flags'] & 0x10 and not m['flags'] & (0x40 | 0x800)
                        and re.fullmatch(r'[A-Za-z_]\w*',m['name']) and m['parameterCount'] <= 8)
    if m['genericContainerIndex'] >= 0 or m['flags'] & 0x2400:
        return None
    if not plain_static and (m['parameterCount'] or not (ctor or m['flags'] & 0x10 and
                                                         m['name'].startswith('get_') and property_of(m,index,[]))):
        return None
    entries = sorted(set(entries))
    if not entries or len(entries) > 128:
        return None
    if index in unavailable:
        raise ValueError('Shared member has an ambiguous or missing registered implementation')
    decl = GenericOwner(t, raw, md, resolver, descriptor, admit_unbounded=specifications is not None)
    open_proof = None
    if decl.unbounded:
        # The declaration alone admits value types, whose bodies are never reference-shared.
        # Every MethodSpec the source registers for this definition must close each such
        # parameter over a reference; one value instantiation leaves the definition unproved.
        rows = sorted(set(specifications(index)))
        if not rows or len(rows) > 4096:
            raise ValueError('Open parameter lacks bounded source instantiations')
        forwarded = {}
        for _, inst in rows:
            arguments = resolver.inst(inst)
            if len(arguments) != len(decl.params):
                raise ValueError('Open parameter has a different source arity')
            for n in decl.unbounded:
                arg = arguments[n]
                if reference_representation(arg, closed_reference):
                    continue
                proof = forwarded_reference(arg) if forwarded_reference is not None else None
                if not proof:
                    raise ValueError('Open parameter has a source instantiation that is not a reference')
                forwarded[proof['typeIndex'],proof['position']] = proof
        open_proof = dict(
            kind='source-instantiations-reference-only',
            parameters=[decl.params[n]['name'] for n in decl.unbounded],
            methodSpecIndices=[spec for spec, _ in rows],
        )
        if forwarded:
            open_proof['forwardedClassParameters'] = list(forwarded.values())
    ret = decl.type(m['returnTypeIndex'])
    if ret['storage'] not in ('bool', 'reference', 'int', 'uint', 'void'):
        return None
    signature = method_rows(md,t,block)[index - t['methodStart']]['signature']
    parameters = decl.parameters_of(m,raw,signature) if m['parameterCount'] else []
    fields = None
    layout_source = None
    implementations = []
    lifted = None
    for spec, inst, sh, fn in entries:
        arguments = resolver.inst(inst)
        if len(arguments) != len(decl.params) or not all(
            reference_representation(a, closed_reference) for a in arguments
        ):
            raise ValueError('Shared body has a nonreference specialization')
        cb = modules[sh][fn]
        if (
            slots[spec] is None
            or cb['bytes'] > 4096
            or cb['typeSignature']
            != dict(
                params=([0x7F] if ctor else []) + [wasm_type(p) for p in parameters] + [0x7F],
                results=[] if ret['identity'] == 'void' else [wasm_type(ret)],
            )
        ):
            raise ValueError('Shared body ABI differs from its declaration')
        source = module_bytes[sh][cb['offset'] : cb['offset'] + cb['bytes']]

        def check_class(n):
            key = (sh, n)
            if runtime_checks.get(key, {}).get('kind') != 'class-metadata-init':
                raise ValueError('Shared class initialization lacks a reviewed source binding')
            return runtime_checks[key]['sourceHelper']

        def lookup(n, init):
            helper = modules[sh].get(n)
            if (
                not helper
                or helper['bytes'] > 64
                or helper['typeSignature'] != dict(params=[0x7F, 0x7F], results=[0x7F])
            ):
                raise ValueError('Shared class lookup ABI differs')
            if class_lookup_body(module_bytes[sh][helper['offset']:helper['offset']+helper['bytes']]) != init:
                raise ValueError('Shared context lookup has additional effects')
            return dict(functionIndex=n, sha256=helper['sha256'], classInitialization=check_class(init))

        def value(idx, kind):
            nonlocal fields, layout_source
            td, ev = read_context(owner, idx, kind)
            if kind == 'type':
                a = decl.parameter(td)
                return Value('typeof(' + a['type'] + ')', 'type-handle', 'type-handle', type=a['type']), ev
            if [decl.parameter(a) for a in td['arguments']] != decl.arguments:
                raise ValueError('Shared class context arguments differ from the owner')
            if fields is None:
                fields, layout_source = decl.static_fields(image, registration, block)
            return Value(
                decl.name, 'type-info', 'metadata', fields, root=-2, type=decl.name, source_type_index=owner
            ), dict(
                ev,
                layoutSource=layout_source,
                staticFields=[
                    dict(
                        offset=k,
                        fieldIndex=f['metadataFieldIndex'],
                        type=f['type'],
                        width=1 << MEMORY[f['storage']][1],
                    )
                    for k, f in fields.items()
                ],
            )

        def method(idx, static=False):
            si, ev = read_context(owner, idx, 'method')
            mi, ca, ma = method_spec(si)
            cm = md['methods'][mi]
            if ca and not ma and static and cm['declaringType'] == owner:
                if ([decl.parameter(a) for a in ca] != decl.arguments or cm['genericContainerIndex'] >= 0
                        or not cm['flags'] & 0x10 or cm['flags'] & (0x40|0x400|0x800|0x2000)
                        or not re.fullmatch(r'[A-Za-z_]\w*',cm['name'])):
                    raise ValueError('Context method does not belong to the same open static owner')
                members = md['methods'][t['methodStart']:t['methodStart']+t['methodCount']]
                if sum(v['name']==cm['name'] and v['parameterCount']==cm['parameterCount'] for v in members) != 1:
                    raise ValueError('Shared static member overload requires an exact managed binding')
                signature = method_rows(md,t,block)[mi-t['methodStart']]['signature']
                params = decl.parameters_of(cm,raw,signature)
                result = decl.type(cm['returnTypeIndex'])
                if result['storage'] not in ('reference','bool','int','uint','float','double','long','ulong','void'):
                    raise ValueError('Unsupported context member result ABI')
                evidence = dict(ev,metadataMethodIndex=mi,token=cm['token'],classArguments=[a['type'] for a in decl.arguments])
                return dict(name=cm['name'],metadataMethodIndex=mi,owner=decl.name,static=True,parameters=params,
                            result=result,methodInfoParameter=False,evidence=evidence), evidence
            if ca or len(ma) != 1:
                raise ValueError('Unsupported shared context method arguments')
            arg = decl.parameter(ma[0])
            ti = cm['declaringType']
            target = md['types'][ti]
            name = csharp_type(resolver.name(ti))
            if (
                not name
                or target['genericContainerIndex'] >= 0
                or bool(cm['flags'] & 0x10) != static
                or cm['flags'] & (0x40 | 0x400 | 0x800)
                or cm['parameterCount']
                or not re.fullmatch(r'[A-Za-z_]\w*', cm['name'])
                or not method_accessible(cm['flags'] & 7, ti, owner)
            ):
                raise ValueError('Shared context target is not an accessible plain method of its dispatch kind')
            ps = method_parameters(raw, cm)
            result = resolver.registered_type(cm['returnTypeIndex'])
            if (
                len(ps) != 1
                or result.get('typeKind') != 30
                or result.get('number') != 0
                or result.get('byRef')
                or result.get('pinned')
                or result.get('genericContainerIndex') != cm['genericContainerIndex']
            ):
                raise ValueError('Shared method result differs from its argument')
            origin = decl.params[ma[0]['number']]
            if ps[0]['flags'] & 8 or ps[0]['flags'] & 16 and not origin['flags'] & 16:
                raise ValueError('Generic method parameter constraints differ')
            for constraint in ps[0]['constraintTypeIndices']:
                need = resolver.registered_type(constraint)
                if (
                    need.get('typeKind') != 18
                    or arg['typeDefinitionIndex'] is None
                    or not compatible(arg['typeDefinitionIndex'], need['typeDefinitionIndex'])
                ):
                    raise ValueError('Generic method constraint is not implied by its caller')
            evidence = dict(ev, metadataMethodIndex=mi, token=cm['token'], classArgument=arg['type'])
            return dict(
                name=cm['name'] + '<' + arg['type'] + '>',
                metadataMethodIndex=mi,
                owner=name,
                static=static,
                parameters=[],
                receiverIdentity=None if static else '18:' + str(ti),
                receiverTypeIndex=None if static else ti,
                result=arg,
                methodInfoParameter=False,
                evidence=evidence,
            ), evidence

        default_value = None
        if ret['storage'] == 'reference':
            default_value = Value(
                'default(' + ret['type'] + ')',
                ret['identity'],
                'reference',
                type=ret['type'],
                source_type_index=ret.get('typeDefinitionIndex'),
            )
        context = OpenContext(
            value,
            method,
            check_class,
            lookup,
            lambda key, at, n: frame_zero(sh, key, at, n),
            module_types[sh],
            default_value,
        )
        empty = False
        if ctor:
            ops, _ = instructions(source, object_abi=True)
            # The registered specialization has no instruction: its base constructors were
            # inlined without an effect, which is the C# constructor with an empty body.
            empty = ops in ([(0x0B,)], [(0x0F,), (0x0B,)])
            if not empty and (ops[:2] != [(0x20, 0), (0x41, 0)] or len(ops) not in (4, 5) or ops[2][0] != 0x10):
                return None
        if empty:
            result = scalar(source, {}, [], 'void', constructor=True)
        else:
            result = object_body(
                m, sh, source, {}, parameters, ret, dict(open_context=context, force_definition_webs=True), decl.name
            )
        if ctor and not empty and not any(
            e['kind'] == 'implicit-base-constructor' for e in result['stateIR']['operations']
        ):
            return None
        if not ctor and not context.proof:
            if not plain_static or methodinfo_live is None:
                return None
            original, _ = instructions(source,object_abi=True,typed_locals=True,state_constants=True)
            if methodinfo_live(original,len(parameters)):
                return None
            context.proof.append(dict(kind='unused-shared-method-info',parameter=len(parameters)))
        if lifted and result['source'] != lifted['source']:
            raise ValueError('Shared implementations have different managed effects')
        lifted = result
        implementations.append(
            dict(
                methodSpecIndex=spec,
                classInstantiationIndex=inst,
                slot=slots[spec],
                segmentSha256=sh,
                functionIndex=fn,
                sha256=cb['sha256'],
                bytes=cb['bytes'],
                context=list(context.proof),
            )
        )
    first = implementations[0]
    return dict(
        lifted,
        type=md['qualifiedNames'][owner],
        typeIndex=owner,
        metadataMethodIndex=index,
        token=m['token'],
        signature=signature,
        qualifiedSignature=signature,
        sharedImplementations=implementations,
        **{k: first[k] for k in ('slot', 'segmentSha256', 'functionIndex', 'sha256')},
        fieldBindings=[],
        parameterBindings=[dict(sourceName=p['sourceParameterName'],nativeName=p['name']) for p in parameters],
        fragment=f'fragments/{index}.cs.txt',
        **(dict(openParameterProof=open_proof) if open_proof else {}),
    )
