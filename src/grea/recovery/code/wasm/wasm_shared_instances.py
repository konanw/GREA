"""Lower registered specializations of an ordinary instance member on an open reference class."""

import re
import struct

from .generic_declarations import method_parameters, type_parameters
from .owner_declarations import method_rows
from .owner_lowering import nested_capture_owner
from .source_signatures import split_arguments
from .wasm_generic_facts import arguments_key, closed, registered_interfaces
from .wasm_metadata_guards import rewrite
from .wasm_context_aliases import expand_instance_aliases
from .wasm_exception_regions import flatten
from .wasm_open_context import CONTEXT_CALL, CONTEXT_VALUE, _definitions
from .wasm_record_structures import instructions, tree
from .wasm_shared_constructors import bound_specializations, template_layout
from .wasm_shared_events import effective_entries
from .wasm_shared_virtuals import dispatch_slots, vtable_reader
from .wasm_state_frames import extract, private_zero_word, strip_dispatch_register
from .wasm_state_ir import Value, csharp_type
from .wasm_value_abi import wasm_type


def parameter_vector(td):
    return td.get("typeKind") == 29 and td["element"].get("typeKind") == 19


class InstanceContext:
    """In a shared instance routine the MethodInfo carries the declaring class RGCTX."""

    def __init__(self, bind, signatures, bind_virtual=None, globals_=(), bind_class=None, bind_type=None,
                 zero_word=None, object_frame=False):
        self.bind = bind
        self.signatures = signatures
        self.bind_virtual = bind_virtual
        self.globals = globals_
        self.bind_class = bind_class
        self.bind_type = bind_type
        self.zero_word = zero_word
        self.object_frame = object_frame
        self.values = {}
        self.calls = {}
        self.proof = []

    def source_calls(self, nodes, method_info):
        # The ordinary IR strips the split dispatch register before frame analysis.
        # Check the import and keep its original identity before that normalization.
        normalized = self.rewrite([*nodes, (0x0B,)], None, method_info)
        for index, entry in enumerate(self.globals):
            if entry == dict(module="wasm_split", name="__wasm_split_waitTableId", type=127, mutable=1):
                stripped = strip_dispatch_register(normalized, index)
                if len(stripped) != len(normalized):
                    self.proof.append(dict(kind="shared-instance-indirect-table-register", globalIndex=index))
                    normalized = stripped
        if any(row[0] in (0x23, 0x24) for row in normalized):
            if not self.zero_word and not self.object_frame:
                raise ValueError("Shared instance uses an unbound WASM global")
            body, frame = extract(normalized)
            if not frame:
                raise ValueError("Shared instance frame does not bind the WASM global")
            index, size = frame["globalIndex"], frame["size"]
            restore = [(0x20, frame["local"]), (0x41, size), (0x6a,), (0x24, index), (0x0b,)]
            balanced = normalized[-5:] == restore
            if not balanced and (0x24, index) in normalized:
                # The frame can be released before the result, kept in another local, is returned.
                last = len(normalized) - 1 - normalized[::-1].index((0x24, index))
                tail = normalized[last + 1:]
                balanced = (normalized[last - 3:last + 1] == restore[:4] and tail[-1:] == [(0x0b,)]
                            and tail[:-1] in ([(0x20, tail[0][1])], [(0x20, tail[0][1]), (0x0f,)])
                            and tail[0][1] != frame["local"])
            if (not 0 <= index < len(self.globals) or self.globals[index].get("type") != 0x7f
                    or self.globals[index].get("mutable") != 1 or not balanced
                    or normalized.count((0x24, index)) != 2):
                raise ValueError("Shared instance lacks a single balanced private frame")
            _, word = private_zero_word(body, frame, self.zero_word) if self.zero_word else (body, None)
            if word:
                self.proof.append(dict(kind="shared-instance-private-zero-word", frame=frame, **word))
            elif (self.object_frame and (self.globals[index].get("module"), self.globals[index].get("name"))
                  in {("env", "__stack_pointer"), ("primary", "global$0")}
                  and not any(row[0] in (0x23, 0x24) for row in body)):
                # The typed object IR must prove every use of the remaining frame cells.
                self.proof.append(dict(kind="shared-instance-private-frame", frame=frame))
            else:
                raise ValueError("Shared instance scratch word has unproved uses")
        return list(self.proof)

    def rewrite(self, code, frame, method_info):
        self.calls.clear()
        self.proof.clear()
        self.values.clear()
        if frame and self.zero_word:
            code, _ = private_zero_word(code, frame, self.zero_word)
        head = [(0x20, method_info), (0x28, 2, 16), (0x28, 2, 96)]
        code = expand_instance_aliases(code,method_info,self.proof)
        reaching = _definitions(code)
        result = []
        i = 0
        while i < len(code):
            if code[i : i + 3] != head:
                result.append(code[i])
                i += 1
                continue
            if self.bind_class and i+4<len(code) and code[i+3][0]==0x41 and code[i+4][0]==0x10:
                if reaching(code[i])!={-1}:
                    raise ValueError("Instance RGCTX class read uses an overwritten MethodInfo")
                slot = code[i+3][1]
                value, proof = self.bind_class(slot,code[i+4][1])
                if self.values.setdefault(slot,value)!=value:
                    raise ValueError("Inconsistent instance RGCTX class")
                self.proof.append(dict(kind="shared-instance-context-class", **proof))
                result.append((CONTEXT_VALUE,slot))
                i += 5
                continue
            entry = code[i : i + 4]
            if (self.bind_type and len(entry)==4 and entry[-1][:2]==(0x28,2) and 0<=entry[-1][2]<4096 and
                    entry[-1][2]%4==0 and code[i+4:i+8]!=entry and reaching(code[i])=={-1}):
                slot = entry[-1][2]//4
                value, evidence = self.bind_type(slot)
                if self.values.setdefault(slot,value)!=value:
                    raise ValueError("Inconsistent instance RGCTX type")
                kind = ("shared-instance-context-method-value" if getattr(value, "identity", None) == "method-info"
                        else "shared-instance-context-type")
                self.proof.append(dict(kind=kind,**evidence))
                result.append((CONTEXT_VALUE,slot))
                i += 4
                continue
            if (
                len(entry) != 4
                or entry[-1][:2] != (0x28, 2)
                or not 0 <= entry[-1][2] < 4096
                or entry[-1][2] % 4
                or code[i + 4 : i + 8] != entry
                or code[i + 8 : i + 9] != [(0x28, 2, 4)]
                or reaching(code[i]) != {-1}
                or reaching(code[i + 4]) != {-1}
            ):
                raise ValueError("Instance RGCTX MethodInfo and function pointer differ")
            at = i + 9
            # A split module may spill the pointer to its table-index global. Only
            # remove the immediate set/get pair when no code observes the spill.
            spill = None
            if at < len(code) and code[at][0] == 0x24:
                spill = code[at][1]
                if (
                    code[at + 1 : at + 2] != [(0x23, spill)]
                    or not 0 <= spill < len(self.globals)
                    or self.globals[spill]
                    != dict(module="wasm_split", name="__wasm_split_waitTableId", type=127, mutable=1)
                ):
                    raise ValueError("Instance RGCTX function pointer escapes")
                at += 2
            if at >= len(code) or code[at][0] != 0x11 or code[at][2] != 0:
                raise ValueError("Instance RGCTX call is not on the original indirect table")
            slot = entry[-1][2] // 4
            target = self.bind(slot, self.signatures.get(code[at][1]))
            if slot in self.calls and self.calls[slot] != target:
                raise ValueError("Inconsistent instance RGCTX declaration")
            self.calls[slot] = target
            self.proof.append(
                dict(
                    kind="shared-instance-context-method",
                    metadataMethodIndex=target["metadataMethodIndex"],
                    tableIndexGlobal=spill,
                    **target["evidence"],
                )
            )
            result.append((CONTEXT_CALL, slot))
            i = at + 1
        return result


def field_target(name):
    """The name the owner declares a field under, or None when it has no C# name.

    An auto-property's backing field is declared as `recoveredBacking_<Property>`, the name every other
    body of the owner uses for it."""
    backing = re.fullmatch(r"<(\w+)>k__BackingField", name)
    target = "recoveredBacking_" + backing[1] if backing else name
    return target if re.fullmatch(r"[A-Za-z_]\w*", target) else None


def object_root(types, parent):
    """The TypeDef of System.Object when `parent` is that type, else None.

    A generic class directly below System.Object has the plain Object constructor as its base call, and an
    optimizer may have removed that empty call."""
    if parent.get("typeKind") != 28:
        return None
    roots = [row["index"] for row in types
             if row["parentTypeIndex"] < 0 and (row["namespace"], row["name"]) == ("System", "Object")]
    return roots[0] if len(roots) == 1 else None


def context_read(nodes, info):
    """Whether a body reads the class context of its MethodInfo argument."""
    head = [(0x20, info), (0x28, 2, 16), (0x28, 2, 96)]
    return any(nodes[k:k+3] == head for k in range(len(nodes) - 2))


def set_aside(nodes, info, outside):
    """Whether the first pass refused a body only for a discarded call result or a value-only class context."""
    if not (any(r[0] in (0x11, 0x36, 0x3A) for r in nodes) or context_read(nodes, info)):
        return False
    return all(r[0] == 0x1A and k and nodes[k-1][0] in (0x10, 0x11) for k, r in enumerate(nodes) if outside(k, r))


def method_value(cm, class_args, margs, owner, container, arity):
    """`new D(this.M)`: the slot holds a plain instance method of this very class, read as a value."""
    if (cm["declaringType"] != owner or cm["genericContainerIndex"] >= 0 or margs or cm["flags"] & 0x2C50
            or not re.fullmatch(r"[A-Za-z_]\w*", cm["name"]) or len(class_args) != arity
            or any(a.get("typeKind") != 19 or a.get("genericContainerIndex") != container or a.get("number") != n
                   for n, a in enumerate(class_args))):
        raise ValueError("Unsupported instance RGCTX method value")
    return Value("sourceMethodInfo", "method-info", "metadata", constant=cm["index"])


def delegate_constructor(definition, cm, constructors, parameters, class_args, margs, signature, *, arity, legal,
                         visible, name):
    """A delegate type declares one runtime-implemented .ctor(object, IntPtr); `new D<T>(x.M)` reaches it here."""
    if (len(constructors) != 1 or not class_args or margs or cm["genericContainerIndex"] >= 0 or len(parameters) != 2
            or cm["flags"] & 0x2450 or definition["flags"] & 7 != 1 or definition["declaringIl2CppTypeIndex"] >= 0
            or definition["genericContainerIndex"] < 0 or len(class_args) != arity or not legal or not visible
            or parameters[0].get("typeKind") != 28 or parameters[1].get("typeKind") != 24
            or any(p.get("byRef") or p.get("pinned") for p in parameters)
            or signature != dict(params=[127, 127, 127, 127], results=[])):
        raise ValueError("Unsupported instance RGCTX delegate constructor")
    if not name:
        raise ValueError("Unrepresentable instance RGCTX constructor")
    return dict(metadataMethodIndex=cm["index"], name=".ctor", owner=name, static=False,
                parameters=[dict(type="object", identity="object", storage="reference"),
                            dict(type="System.IntPtr", identity="method-pointer", storage="method-pointer")],
                result=dict(identity="void", storage="void", type="void"), constructor=True, delegateConstructor=True,
                methodInfoParameter=False, receiverTypeIndex=definition["index"], receiverTypeName=name,
                receiverClassArguments=class_args)


def declaring_member_contract(cm, declaring, parameters, result, *, base, property_of):
    """Preserve the direct call semantics of a declaring-class RGCTX slot."""
    flags, name = cm['flags'], cm['name']
    if (flags & 0x2410 or not re.fullmatch(r'[A-Za-z_]\w*', name)
            or flags & 0x40 and not base):
        raise ValueError('Unsupported instance RGCTX callee')
    if flags & 0x800:
        prop = property_of(cm, cm['index'], parameters) if property_of else None
        if (not prop or prop['propertyIndexParameters']
                or (prop['propertyKind'] == 'get' and (parameters or result['storage'] == 'void'))
                or (prop['propertyKind'] == 'set' and (len(parameters) != 1 or result['storage'] != 'void'))):
            raise ValueError('Instance RGCTX slot lacks a supported source property')
        return prop
    if flags & 0x40 and sum(m['name'] == name for m in declaring) != 1:
        raise ValueError('Instance RGCTX direct base call has ambiguous member lookup')
    return {}


def field_retry(lower, instance_field):
    """Lower a body; when only another class's nonpublic field stops it, lower it again through that
    class's generated field accessor. The retry counts only if the body then needs such an accessor."""
    try:
        return lower({})
    except ValueError as refusal:
        if not instance_field or not ("field offset" in str(refusal) or "field receiver lacks proved layout" in str(refusal)):
            raise
        try:
            body = lower(dict(instance_field=instance_field))
        except (ValueError, IndexError, KeyError):
            raise refusal from None
        if not body.get("requiredFieldAccessors"):
            raise refusal from None
        return body


def recover(m, t, **options):
    refused = []
    shared = _recover(m, t, refused=refused, **options)
    if shared is None and refused:
        # Retry only the body the first pass set aside: it discards a call result (`X.Add(...)` whose
        # value is unused) or reads its class context only as a value. Any refusal keeps the first answer.
        try:
            return _recover(m, t, dropped_results=True, **options)
        except (ValueError, KeyError, IndexError):
            return None
    return shared


def _recover(
    m,
    t,
    *,
    resolver,
    blocks,
    registrations,
    slots,
    functions,
    modules,
    data,
    types,
    imports,
    bindings,
    specifications,
    method_spec,
    sharing,
    variants,
    reference,
    context,
    initializer,
    describe,
    substitute,
    ancestors,
    accessible,
    object_body,
    lookup_class=None,
    property_of=None,
    frame_zero=None,
    scalar_width=None,
    context_target=None,
    decorate=None,
    reference_bound=None,
    value_variants=None,
    by_ref_kind=None,
    dropped_results=False,
    refused=None,
    instance_field=None,
    typed_body=False,
):
    if (
        not registrations
        or t["genericContainerIndex"] < 0
        or m["genericContainerIndex"] >= 0
        or m["flags"] & 0x2410
        or (t["declaringIl2CppTypeIndex"] >= 0 and not nested_capture_owner(t,resolver))
        or m["name"].startswith(".") and (m["name"] != ".ctor" or m["parameterCount"])
        or m["parameterCount"] > 8
    ):
        return None
    md, raw = resolver.metadata, resolver.raw_metadata
    fields = md["fields"]
    owner, index = t["index"], m["index"]
    variables = type_parameters(raw, t)
    capture = t["declaringIl2CppTypeIndex"] >= 0
    names = [v["name"] for v in variables]
    name = csharp_type(resolver.name(owner))
    if not name or not names or any(not re.fullmatch(r"[A-Za-z_]\w*", n) for n in names):
        return None
    owner_name = name + "<" + ", ".join(names) + ">"
    virtual_entry = vtable_reader(raw, md["types"])
    signature = method_rows(md, t, blocks[owner])[index - t["methodStart"]]["signature"]
    spelling = split_arguments(signature.split("(", 1)[1].split(")", 1)[0])
    if len(spelling) != m["parameterCount"]:
        raise ValueError("Shared instance parameter count differs")
    param_names = [s.split(" = ")[0].rsplit(" ", 1)[-1] for s in spelling]
    if any(not re.fullmatch(r"@?[A-Za-z_]\w*", s) for s in param_names):
        return None
    start, size = struct.unpack_from("<II", raw, 8 + 10 * 8)

    def param_types(method):
        n, first = method["parameterCount"], method["parameterStart"]
        if n and (size % 12 or first < 0 or first + n > size // 12):
            raise ValueError("Shared instance parameters outside original metadata")
        return [
            resolver.registered_type(struct.unpack_from("<i", raw, start + (first + k) * 12 + 8)[0])
            for k in range(n)
        ]

    args = param_types(m)
    result = resolver.registered_type(m["returnTypeIndex"])
    if any(td.get("pinned") or td.get("byRef") for td in [*args, result]):
        if property_of and not m['flags']&0x40 and any(td.get('byRef') for td in args) and not any(td.get('pinned') for td in [*args,result]):
            from .wasm_instance_forwarders import recover as forward
            try:
                return forward(m,t,signature,param_names,resolver=resolver,param_types=param_types,variables=variables,
                               registrations=registrations,slots=slots,functions=functions,modules=modules,data=data,types=types,
                               imports=imports,bindings=bindings,specifications=specifications,method_spec=method_spec,sharing=sharing,
                               variants=variants,context=context,accessible=accessible,property_of=property_of,substitute=substitute,
                               reference=reference,make_context=InstanceContext)
            except ValueError:
                return None
        return None
    vector_member = any(map(parameter_vector, [*args, result]))
    for field in fields[t["fieldStart"] : t["fieldStart"] + t["fieldCount"]]:
        if vector_member:
            break
        try:
            vector_member = parameter_vector(resolver.registered_type(field["typeIndex"]))
        except ValueError:
            # An unrelated unresolved field cannot identify a vector. Any field
            # actually used by this routine is still checked against its layout.
            continue
    sample = next(iter(registrations))
    first = modules[sample[2]][sample[3]]["typeSignature"]
    effective = effective_entries(
        registrations, slots, functions, modules, data, types, imports, bindings, abi=first
    )
    proofs = []
    lifted = None
    layout_used = None

    def legal_argument(td, depth=0):
        if depth > 16 or td.get("pinned") or td.get("byRef"):
            return False
        if td["typeKind"] == 19:
            n = td["number"]
            return (
                td["genericContainerIndex"] == t["genericContainerIndex"]
                and 0 <= n < len(names)
                and td["name"] == names[n]
            )
        if td["typeKind"] == 21:
            return bool(td["arguments"]) and all(legal_argument(v, depth + 1) for v in td["arguments"])
        if td["typeKind"] == 29:
            return legal_argument(td["element"], depth + 1)
        return closed(td)

    value_entries = {}
    for (spec, slot, sh, fn), shadowed in sorted(effective.items()):
        cb = modules[sh][fn]
        if cb["bytes"] > (2048 if value_variants else 768):
            return None
        if value_variants and not all(closed(a) and reference(a) for a in method_spec(spec)[1]):
            # Lowered from the reference-shared body only; each value instantiation is proved against it below.
            value_entries[spec, slot, sh, fn] = shadowed
            continue
        original = data[sh][cb["offset"] : cb["offset"] + cb["bytes"]]
        code, _ = instructions(original, state_constants=True, typed_locals=True, object_abi=True)
        nodes = flatten(rewrite(tree(code), initializer(sh), resolver.usage, []))
        # A native helper can take the address of a managed field. The object IR
        # still has to prove the helper's effect, field width and writable layout.
        field_addresses = {
            k for k in range(2, len(nodes) - 2)
            if nodes[k] == (0x6A,) and nodes[k-2] == (0x20, 0) and nodes[k-1][0] == 0x41
            and nodes[k+1] == (0x41, 4) and nodes[k+2][0] == 0x10
        }
        load_getter = (
            m["name"].startswith("get_")
            and not m["parameterCount"]
            and len(nodes) in (2, 3)
            and nodes[0] == (0x20, 0)
            and nodes[1][0] in (0x28, 0x2D)
            and nodes[2:] in ([], [(0x0F,)])
        )
        vector_access = vector_member and any(row[0] == 0x28 for row in nodes)
        field_call = any(nodes[k] == (0x20, 0) and nodes[k+1][:2] == (0x28, 2)
                         for k in range(len(nodes)-1)) and any(row[0] == 0x11 for row in nodes)
        def outside(k, r):
            return (
                r[0] not in (0x02, 0x04, 0x05, 0x0B, 0x0C, 0x0D, 0x0F, 0x10, 0x11, 0x20, 0x21, 0x22,
                             0x23, 0x24, 0x28, 0x2D, 0x36, 0x3A, 0x41, 0x45, 0x46)
                and k not in field_addresses
                and not (field_call and r[0] in (0x4e, 0x6a, 0x6b))
                and not (vector_access and r[0] in (0x03, 0x1B, 0x47, 0x48, 0x4A, 0x4C, 0x6A, 0x6B, 0x74))
            )
        # Typed lowering still verifies the ABI, receivers, layout, context uses
        # and every instruction when the fast shape check is bypassed.
        info = len(cb["typeSignature"]["params"]) - 1
        if not value_variants and not typed_body and (
            not load_getter and not field_addresses and not vector_access
            and not any(r[0] in (0x11, 0x36, 0x3A) for r in nodes)
            and not (dropped_results and context_read(nodes, info))
            or any(outside(k, r) and not (dropped_results and r[0] == 0x1A) for k, r in enumerate(nodes))
        ):
            if refused is not None and not dropped_results and set_aside(nodes, info, outside):
                refused.append(index)
            return None
        definition, concrete, method_args = method_spec(spec)
        if (
            definition != index
            or method_args
            or len(concrete) != len(variables)
            or not all(map(closed, concrete))
        ):
            raise ValueError("Invalid registered instance member specialization")

        vector_elements = {}

        def desc(td):
            if td.get("pinned") or td.get("byRef"):
                raise ValueError("Unsupported indirect shared instance argument")
            if td["typeKind"] == 1:
                return dict(type="void", identity="void", storage="void")
            if td["typeKind"] == 19:
                n = td["number"]
                if (
                    td["genericContainerIndex"] != t["genericContainerIndex"]
                    or not 0 <= n < len(concrete)
                    or td["name"] != names[n]
                    or not reference(concrete[n])
                ):
                    raise ValueError("Shared instance class variable is not a proven reference")
                entry = dict(
                    type=names[n], storage="reference", identity=f"class-var:{t['genericContainerIndex']}:{n}"
                )
                if capture:
                    constraints = [resolver.registered_type(i) for i in variables[n]["constraintTypeIndices"]]
                    bases = [c["typeDefinitionIndex"] for c in constraints if c.get("typeKind")==18
                             and not md["types"][c["typeDefinitionIndex"]]["flags"] & 0x20]
                    if len(bases)==1:
                        entry["typeDefinitionIndex"] = bases[0]
                return entry
            if parameter_vector(td):
                element = desc(td["element"])
                name = element["type"] + "[]"
                if csharp_type(td["name"]) != name:
                    raise ValueError("Shared instance array disagrees with its declaring element")
                # The shared native reference is null for every registered
                # specialization; default(T) also compiles in the open owner.
                vector_elements[name] = dict(element, qualifiedNull=True)
                return dict(type=name, storage="reference", identity="array:" + name)
            if td["typeKind"] == 21 and td["definition"]["typeKind"] == 18:
                managed = csharp_type(td["name"])
                if not managed or not legal_argument(td):
                    raise ValueError("Unrepresentable instance generic reference")
                if capture and decorate and closed(td):
                    return decorate(describe(td, owner, False), owner)
                return dict(
                    type=managed,
                    identity="generic:" + managed,
                    storage="reference",
                    typeDefinitionIndex=td["definition"]["typeDefinitionIndex"],
                )
            if not closed(td):
                raise ValueError("Unsupported open instance value")
            return describe(td, owner, False)

        ps = [dict(desc(td), name=n.lstrip("@")) for td, n in zip(args, param_names)]
        ret = desc(result)
        abi = dict(
            params=[127, *map(wasm_type, ps), 127],
            results=[] if ret["storage"] == "void" else [wasm_type(ret)],
        )
        if abi != cb["typeSignature"] or any(d.get("storage") == "struct" for d in [*ps, ret]):
            raise ValueError("Shared instance signature differs from the registered WASM ABI")
        chain = dict(ancestors(owner, concrete))

        def bind_class(slot, fn):
            td, evidence = context(owner, slot, "class")
            if capture and td.get("typeKind")==19:
                descriptor = desc(td)
                position = td["number"]
                if not (variables[position]["flags"] & 4 or descriptor.get("typeDefinitionIndex") is not None):
                    raise ValueError("Captured class parameter lacks a declared reference constraint")
                return Value("sourceClass","type-info","metadata",type=descriptor["type"],source_type_index=descriptor.get("typeDefinitionIndex"),
                             open_identity=descriptor["identity"]),dict(evidence,type=descriptor["type"],lookup=lookup_class(sh,fn))
            if parameter_vector(td):
                name = desc(td)["type"]
                return Value("sourceClass", "type-info", "metadata", type=name), dict(
                    evidence, type=name, lookup=lookup_class(sh, fn)
                )
            definition = td.get("definition", {})
            if definition.get("typeKind")!=18 or not legal_argument(td):
                raise ValueError("Unsupported instance RGCTX class")
            name = desc(td)["type"]
            value = Value("sourceClass", "type-info", "metadata", type=name,
                          generic_definition=definition["typeDefinitionIndex"],generic_arguments=td["arguments"])
            return value, dict(evidence,type=name,lookup=lookup_class(sh,fn))

        def bind_target(slot):
            spec_index, evidence = context(owner, slot, "method")
            target, class_args, margs = method_spec(spec_index)
            cm = md["methods"][target]
            value = method_value(cm, class_args, margs, owner, t["genericContainerIndex"], len(variables))
            return value, dict(evidence, metadataMethodIndex=target, token=cm["token"], use="delegate-target")

        def bind_type(slot):
            try:
                td, evidence = context(owner,slot,"type")
            except ValueError as refusal:
                try:
                    return bind_target(slot)
                except ValueError:
                    raise refusal from None
            name = csharp_type(td["name"])
            if not name or not legal_argument(td):
                raise ValueError("Unsupported instance RGCTX type token")
            return Value("typeof("+name+")","type-handle","type-handle",type=name),dict(evidence,type=name)

        def delegate_definition(definition):
            parent = definition["parentTypeIndex"]
            return parent >= 0 and resolver.registered_type(parent).get("name") == "System.MulticastDelegate"

        def bind_delegate(cm, definition, class_args, margs, signature, evidence):
            ti = definition["index"]
            first = definition["methodStart"]
            constructors = [x for x in md["methods"][first:first+definition["methodCount"]] if x["name"] == ".ctor"]
            bound = delegate_constructor(
                definition, cm, constructors, param_types(cm), class_args, margs, signature,
                arity=len(type_parameters(raw, definition)), legal=all(map(legal_argument, class_args)),
                visible=accessible(cm["flags"] & 7, ti, owner),
                name=csharp_type(resolver.name(ti)+"<"+",".join(a["name"] for a in class_args)+">"))
            return dict(bound, evidence=dict(evidence, token=cm["token"], binding="generic-instance-constructor",
                                             delegate=True))

        def bind(at, signature):
            spec_index, evidence = context(owner, at, "method")
            target, class_args, margs = method_spec(spec_index)
            cm = md["methods"][target]
            ti = cm["declaringType"]
            if context_target and cm["name"] != ".ctor" and (capture or class_args and ti not in chain):
                if (not all(map(legal_argument,[*class_args,*margs]))
                        or len(class_args)!=len(type_parameters(raw,md["types"][ti]))
                        or len(margs)!=len(method_parameters(raw,cm))):
                    raise ValueError("Captured method specification does not match its declaring arguments")
                def specialized(i):
                    td = resolver.registered_type(i)
                    direction = by_ref_kind(i) if by_ref_kind and td.get("byRef") and not td.get("pinned") else None
                    if not direction:
                        return desc(substitute(td,(class_args,margs)))
                    # `out T` / `ref T`: close the referent, then keep the direction the substitution drops.
                    return dict(desc(substitute(dict(td,byRef=False),(class_args,margs))),byRef=direction)
                target_method = context_target(owner,spec_index,signature,specialize=specialized)
                return dict(target_method,evidence=dict(target_method["evidence"],**evidence))
            if cm["name"]==".ctor":
                definition = md["types"][ti]
                if delegate_definition(definition):
                    return bind_delegate(cm, definition, class_args, margs, signature, evidence)
                if (not class_args or cm["genericContainerIndex"]>=0 or margs
                        or cm["flags"]&0x2450 or cm["flags"]&0x1800!=0x1800 or definition["flags"]&7!=1
                        or definition["declaringIl2CppTypeIndex"]>=0
                        or definition["genericContainerIndex"]<0 or len(class_args)!=len(type_parameters(raw,definition))
                        or not all(map(legal_argument,class_args)) or not accessible(cm["flags"] & 7,ti,owner)
                        or resolver.registered_type(cm["returnTypeIndex"])["typeKind"]!=1):
                    raise ValueError("Unsupported instance RGCTX constructor")
                parameters = [desc(substitute(td,(class_args,[]))) for td in param_types(cm)]
                if (any(p["storage"]=="struct" for p in parameters) or
                        signature!=dict(params=[127,*map(wasm_type,parameters),127],results=[])):
                    raise ValueError("Instance RGCTX constructor signature differs")
                rendered = csharp_type(resolver.name(ti)+"<"+",".join(a["name"] for a in class_args)+">")
                if not rendered:
                    raise ValueError("Unrepresentable instance RGCTX constructor")
                return dict(metadataMethodIndex=target,name=".ctor",owner=rendered,static=False,parameters=parameters,
                            result=dict(identity="void",storage="void",type="void"),constructor=True,methodInfoParameter=False,
                            receiverTypeIndex=ti,receiverTypeName=rendered,receiverClassArguments=class_args,
                            evidence=dict(evidence,token=cm["token"],binding="generic-instance-constructor"))
            if cm["flags"]&0x10:
                if (class_args or md["types"][ti]["declaringIl2CppTypeIndex"]>=0 or md["types"][ti]["genericContainerIndex"]>=0 or
                        cm["flags"]&0x2c40 or not margs or len(margs)!=len(method_parameters(raw,cm)) or
                        not all(map(legal_argument,margs)) or not accessible(cm["flags"]&7,ti,owner) or
                        not re.fullmatch(r"[A-Za-z_]\w*",cm["name"])):
                    raise ValueError("Unsupported static instance-context method")
                parameters = [desc(substitute(td,([],margs))) for td in param_types(cm)]
                returns = desc(substitute(resolver.registered_type(cm["returnTypeIndex"]),([],margs)))
                rendered = [csharp_type(a["name"]) for a in margs]
                if (None in rendered or any(p["storage"]=="struct" for p in [*parameters,returns]) or
                        signature!=dict(params=[*map(wasm_type,parameters),127],
                                        results=[] if returns["storage"]=="void" else [wasm_type(returns)])):
                    raise ValueError("Static instance-context method signature differs")
                return dict(metadataMethodIndex=target,name=cm["name"]+"<"+", ".join(rendered)+">",owner=resolver.name(ti),
                            static=True,parameters=parameters,result=returns,methodInfoParameter=False,
                            evidence=dict(evidence,token=cm["token"],binding="generic-instance-static-method"))
            if (cm["genericContainerIndex"] >= 0 or margs or ti not in chain
                    or not accessible(cm["flags"] & 7, ti, owner)):
                raise ValueError("Unsupported instance RGCTX callee")
            parent = resolver.registered_type(t["parentTypeIndex"])
            if ti == owner:
                if len(class_args) != len(variables) or any(
                    a["typeKind"] != 19
                    or a["genericContainerIndex"] != t["genericContainerIndex"]
                    or a["number"] != n
                    for n, a in enumerate(class_args)
                ):
                    raise ValueError("Instance RGCTX callee has different class arguments")
            elif parent.get("definition", {}).get("typeDefinitionIndex") != ti or arguments_key(
                class_args
            ) != arguments_key(parent["arguments"]):
                raise ValueError("Instance RGCTX callee is not on the declared base")
            parameters = [desc(substitute(v, (class_args, []))) for v in param_types(cm)]
            returns = desc(substitute(resolver.registered_type(cm["returnTypeIndex"]), (class_args, [])))
            definition = md['types'][ti]
            start = definition['methodStart']
            members = md['methods'][start:start + definition['methodCount']]
            contract = declaring_member_contract(cm, members, parameters, returns, base=ti != owner,
                                                 property_of=property_of)
            if signature != dict(
                params=[127, *map(wasm_type, parameters), 127],
                results=[] if returns["storage"] == "void" else [wasm_type(returns)],
            ):
                raise ValueError("Instance RGCTX callee signature differs from indirect call")
            return dict(
                metadataMethodIndex=target,
                name=cm["name"],
                owner=resolver.name(ti),
                static=False,
                parameters=parameters,
                receiverIdentity="owner",
                receiverTypeIndex=ti,
                result=returns,
                methodInfoParameter=False,
                directBaseMember=ti != owner,
                declaringInstanceContext=True,
                evidence=dict(evidence, token=cm["token"], binding="generic-instance-context",
                              **(dict(propertyToken=contract['propertyToken']) if contract else {})),
                **contract,
            )

        def bind_virtual(info, slot):
            entry = virtual_entry(owner, slot)
            if not entry or entry[0] != 3 or not 0 <= entry[1] < len(md["methods"]):
                raise ValueError("Shared virtual receiver lacks a MethodDef in its source vtable")
            cm = md["methods"][entry[1]]
            if (
                cm["declaringType"] != owner
                or cm["slot"] != slot
                or cm["flags"] & 0x810
                or not cm["flags"] & 0x40
                or cm["genericContainerIndex"] >= 0
                or not re.fullmatch(r"[A-Za-z_]\w*", cm["name"])
            ):
                raise ValueError("Shared virtual call differs from declaring vtable")
            parameters = list(map(desc, param_types(cm)))
            returns = desc(resolver.registered_type(cm["returnTypeIndex"]))
            if (
                info["structReturn"]
                or info.get("argumentCopies")
                or "struct" in [d["storage"] for d in [*parameters, returns]]
                or info["arguments"] != list(map(wasm_type, parameters))
                or info["results"] != ([] if returns["storage"] == "void" else [wasm_type(returns)])
            ):
                raise ValueError("Shared virtual invoker differs from declared ABI")
            return dict(
                metadataMethodIndex=cm["index"],
                name=cm["name"],
                owner=owner_name,
                static=False,
                parameters=parameters,
                result=returns,
                invoker="virtual",
                dispatchSlot=slot,
                dispatchTypeIndex=owner,
                receiverIdentity="owner",
                receiverTypeIndex=owner,
                evidence=dict(
                    info["evidence"],
                    dispatch="virtual",
                    slot=slot,
                    token=cm["token"],
                    vtableTypeIndex=owner,
                    vtableMethodIndex=entry[1],
                ),
            )

        actual_fields = {}
        layout = []
        if (
            load_getter or field_addresses
            or any(r[0] in (0x36, 0x3A) for r in nodes)
            or any(r[:2] == (0x28, 2) and k and nodes[k - 1] == (0x20, 0) for k, r in enumerate(nodes))
        ):
            layout = template_layout(
                resolver, blocks, t, specialize=lambda ti, td: substitute(td, (chain[ti], [])), scalar_width=scalar_width
            )
            for field in layout:
                if field["typeIndex"] != owner:
                    continue
                f = fields[field["fieldIndex"]]
                attrs = (
                    resolver.image.word(
                        resolver.image.word(
                            resolver.image.word(resolver.registration + 28) + 4 * f["typeIndex"]
                        )
                        + 4
                    )
                    & 0xFFFF
                )
                target = field_target(f["name"])
                if attrs & 0x40 or target is None:
                    continue
                declared_type = resolver.registered_type(f["typeIndex"])
                field_desc = (describe(declared_type, owner, True)
                              if field.get('recordAlignment') and declared_type.get('typeKind') == 17
                              else desc(declared_type))
                if declared_type.get("definition", {}).get("typeKind") == 18:
                    field_desc.update(
                        genericDefinitionIndex=declared_type["definition"]["typeDefinitionIndex"],
                        genericArguments=declared_type["arguments"],
                    )
                actual_fields[field["offset"]] = dict(
                    field_desc,
                    target=target,
                    offset=field["offset"],
                    metadataFieldIndex=f["index"],
                    declaringTypeIndex=owner,
                    sourceFieldVisibility=attrs & 7,
                    **(dict(sourceFieldReadonly=True) if attrs&0x20 else {}),
                )
        opened = InstanceContext(bind, types[sh], bind_virtual, bindings[sh]["globals"],
                                 bind_class if lookup_class else None, bind_type,
                                 (lambda key, at, size: frame_zero(sh, key, at, size)) if vector_access and frame_zero else None,
                                 object_frame=field_call)
        opened.interface_constraints = {}
        opened.default_identities = set()
        for n, variable in enumerate(variables):
            identity = f"class-var:{t['genericContainerIndex']}:{n}"
            if reference_bound and reference_bound(variable)[0] == "unbounded":
                opened.default_identities.add(identity)
            for ti, registered in registered_interfaces(resolver, variable).items():
                opened.interface_constraints[identity, variable["name"], ti] = registered
        source_calls = opened.source_calls(nodes, len(abi["params"]) - 1)
        options = dict(open_context=opened, force_definition_webs=True, vector_elements=vector_elements)
        root_base = False
        if m["name"] == ".ctor":
            parent = resolver.registered_type(t["parentTypeIndex"])
            root = object_root(md["types"], parent)
            if root is not None:
                root_base = True
                options["base_constructor_of"] = root
            elif parent.get("definition", {}).get("typeKind") != 18 or not legal_argument(parent):
                return None
            else:
                options["base_constructor_of"] = lambda target: (
                    target.get("receiverTypeIndex") == parent["definition"]["typeDefinitionIndex"]
                    and arguments_key(target.get("receiverClassArguments") or []) == arguments_key(parent["arguments"]))
        body = field_retry(
            lambda extra: object_body(m, sh, original, actual_fields, ps, ret, dict(options, **extra), owner_name),
            instance_field and (lambda ti, at: instance_field(owner, ti, at)),
        )
        if m["name"] == ".ctor":
            base = [op for op in body["stateIR"]["operations"] if op["kind"] == "implicit-base-constructor"]
            if len(base) > 1 or not base and not root_base:
                raise ValueError("Shared constructor lacks a unique direct base constructor call")
            if base:
                body.update(baseConstructor=dict(metadataMethodIndex=base[0]["metadataMethodIndex"], owner=parent["name"],
                                                 initializer=" : base()"))
            body.update(constructorBody=body.get("constructorBody", body["source"]))
        effects = ("source", "dependenciesNotClaimedRestored", "constructorBody", "fieldInitializers", "baseConstructor")
        if lifted and any(body.get(key) != lifted.get(key) for key in effects):
            raise ValueError("Registered instance bodies have different managed effects")
        if layout_used is not None and layout_used != layout:
            raise ValueError("Registered receiver layouts differ")
        lifted, layout_used = body, layout
        proofs.append(
            dict(
                methodSpecIndex=spec,
                slot=slot,
                segmentSha256=sh,
                functionIndex=fn,
                sha256=cb["sha256"],
                shadowedForwarders=shadowed,
                context=source_calls,
            )
        )
    variant_evidence = None
    if value_variants:
        if not proofs or not value_entries:
            return None
        lowered = {(r["segmentSha256"], r["functionIndex"]) for r in proofs}
        separate = {key: shadowed for key, shadowed in value_entries.items() if (key[2], key[3]) not in lowered}
        variant_evidence = [dict(methodSpecIndex=key[0], slot=key[1], segmentSha256=key[2], functionIndex=key[3],
                                 representation="reference-shared-function") for key in sorted(value_entries) if key not in separate]
        if separate:
            shared_keys = {key: shadowed for key, shadowed in effective.items() if key not in value_entries}
            variant_evidence += value_variants({**shared_keys, **separate})
    bindings_proof = bound_specializations(
        [n for n, _ in specifications], {r["methodSpecIndex"] for r in proofs} | {key[0] for key in value_entries},
        method_spec, sharing, variants
    )
    virtual = {}
    if m['flags']&0x40:
        uses = dispatch_slots(raw,md['types'],m,{r['methodSpecIndex'] for r in bindings_proof},registered_owner=True)
        virtual = dict(virtualDispatch=uses)
    return dict(
        lifted,
        **virtual,
        type=md["qualifiedNames"][owner],
        typeIndex=owner,
        metadataMethodIndex=index,
        token=m["token"],
        signature=signature,
        qualifiedSignature=signature,
        sharedImplementations=proofs,
        sharedInstance=dict(specializations=bindings_proof, fieldLayout=layout_used,
                            **(dict(valueImplementations=variant_evidence) if variant_evidence else {})),
        **{k: proofs[0][k] for k in ("slot", "segmentSha256", "functionIndex", "sha256")},
        fieldBindings=[],
        parameterBindings=[dict(sourceName=n, nativeName=n) for n in param_names],
        fragment=f"fragments/{index}.cs.txt",
    )
