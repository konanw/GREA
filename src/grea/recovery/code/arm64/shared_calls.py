"""Bind MethodSpec operands to proven AAPCS64 shared bodies."""

from dataclasses import dataclass
from functools import lru_cache
import re
import struct

from .layout import PRIMITIVE, ByReference, ClosedReference, Gap, RefClass, ReferenceVector, ValueVector, WIDTH
from .player_aggregates import abi_record, abi_registers


@dataclass(frozen=True)
class SharedSignature:
    receiver: object
    parameters: tuple
    result: object

    def boundary_parameters(self, layout):
        if self.receiver is None:
            return self.parameters
        receiver = self.receiver if layout.is_ref(self.receiver) else ByReference(self.receiver, "ref")
        return (receiver, *self.parameters)


class SharedCalls:
    def __init__(self, registration, runtime):
        from .rgctx_dispatch import resolve

        self.registration = registration
        self.context_method = lru_cache(maxsize=4096)(lambda source, index: resolve(self, source, index))
        self.runtime = runtime
        self.signature = lru_cache(maxsize=8192)(self.signature)
        self.void_tail_chain = lru_cache(maxsize=1024)(self.void_tail_chain)

    def signature(self, target, spec):
        registration = self.registration
        try:
            method, owner_args, method_args = registration.generic_call(spec, target)
        except (Gap, ValueError):
            return None
        return self.resolved_signature(method, owner_args, method_args)

    def resolved_signature(self, method, owner_args, method_args):
        from .player_calls import method_type

        registration = self.registration
        layout = registration.layout
        owner = method["declaringType"]
        if (method["flags"] & 0x2400 or method["implementationFlags"] & 3
                or bool(owner_args) != (layout.types[owner]["genericContainerIndex"] >= 0)
                or bool(method_args) != (method["genericContainerIndex"] >= 0)
                or not (owner_args or method_args)):
            return None
        closed = ClosedReference(owner, owner_args) if owner_args else None
        if closed:
            owner_first, names = registration.generic_parameters(owner)
            if len(names) != len(owner_args):
                raise Gap("shared call has an invalid generic owner arity")
        if method_args:
            start, size = layout.tables[14]
            container = method["genericContainerIndex"]
            if not 0 <= container < size // 16:
                raise Gap("shared call lacks a registered method container")
            definition, arity, is_method, method_first = struct.unpack_from("<4i", layout.raw, start + 16 * container)
            if (definition, arity, is_method) != (method["index"], len(method_args), 1):
                raise Gap("shared call has an invalid generic method arity")

        def resolve(index):
            _, bits = layout.descriptor(index)
            if closed and not method_args and bits & 0x7fff0000 == 0x150000:
                # Standalone projection can prove sequential generic records
                # beyond the framework-specific Player signature inventory.
                from .player_specializations import projected_signature_kind

                kind = projected_signature_kind(registration, index, context=closed)
                if not layout.is_ref(kind):
                    layout.value_record(kind)
                    return kind
            # A vector is one reference even when its elements are records.
            # Follow only a registered, unmodified VAR or MVAR descriptor.
            if bits in (0x1d0000, 0x201d0000, 0x201d0002):
                descriptor = registration.elf.pointer(layout.type_ptrs + 8 * index)
                element = registration.type_pointers.get(registration.elf.pointer(descriptor))
                if element is not None and layout.descriptor(element)[1] in (0x130000, 0x1e0000):
                    item = registration.generic_type(element, closed, resolve_method)
                    if isinstance(item, ValueVector) or not (isinstance(item, int) or item in WIDTH or layout.is_ref(item)):
                        raise Gap("unsupported shared vector element")
                    vector = ReferenceVector(item)
                    if bits & 0x20000000:
                        return ByReference(vector, "out" if bits & 2 else "ref")
                    return vector
            return registration.generic_type(index, closed, resolve_method)

        def resolve_method(index):
            return method_type(layout, method, method_args, index)

        def parameter(index):
            # Only top-level addresses have an argument lifetime proof.
            ordinal, bits = layout.descriptor(index)
            if bits in (0x20130000, 0x20130002) and closed:
                arguments, first = owner_args, owner_first
            elif bits in (0x201e0000, 0x201e0002) and method_args:
                arguments, first = method_args, method_first
            elif bits & 0x7f000000 == 0x20000000 and (
                    bits >> 16 & 255 in (0x11, 0x12) or PRIMITIVE.get(bits >> 16 & 255) in WIDTH):
                return layout.signature_kind(index)
            else:
                kind = resolve(index)
                if isinstance(kind, RefClass) and layout.is_ref(kind.definition):
                    return ByReference(kind.definition, kind.direction)
                return kind
            if not 0 <= first <= ordinal < first + len(arguments):
                raise Gap("shared byref parameter outside its generic container")
            element = arguments[ordinal - first]
            if isinstance(element, int) and layout.bits[element] & 1:
                if layout.bits[element] & 2:
                    if layout.scalar(element) not in ("byte", "sbyte", "short", "ushort", "int", "uint", "long", "ulong"):
                        raise Gap("unproven shared enum storage")
                else:
                    layout.value_record(element)
            elif isinstance(element, ValueVector) or not (layout.is_ref(element) or element in WIDTH):
                raise Gap("unsupported shared byref element")
            return ByReference(element, "out" if bits & 2 else "ref")

        receiver = None if method["flags"] & 16 else closed or owner
        result = method["returnTypeIndex"]
        if (closed and receiver is not None and not layout.is_ref(receiver) and not method_args
                and layout.descriptor(result)[1] == 0x20130000):
            result = parameter(result)
        else:
            result = resolve(result)
        return SharedSignature(receiver, tuple(kind for kind, _ in layout.parameters(method, parameter)), result)

    def needs_receiver_address(self, layout, target, signature):
        if signature.receiver is None or layout.is_ref(signature.receiver):
            return False
        return (bool(signature.parameters) or signature.result != "void"
                or self.void_tail_chain(target) != (target,)
                or self.runtime.instructions(target, limit=4) != (("ret", ""),))

    def bind(self, lower, target, contexts):
        matches, unsupported = [], None
        for gp, spec, slot in contexts:
            try:
                signature = self.signature(target, spec)
                if signature is None:
                    continue
                if self.needs_receiver_address(lower.layout, target, signature):
                    if not getattr(lower.bindings, "open_closure", False):
                        raise Gap("unproven shared value-type receiver ABI")
                    receiver = signature.receiver
                    # A generic method can live on a non-generic struct.
                    # Keep the registered instance as ref, never a scalar copy.
                    if isinstance(receiver, int):
                        if (lower.layout.bits[receiver] & 0x10003 != 1
                                or lower.layout.types[receiver]["genericContainerIndex"] >= 0
                                or not lower.layout.value_record(receiver).register_layout):
                            raise Gap("unproven shared value-type receiver ABI")
                    elif isinstance(receiver, ClosedReference):
                        lower.layout.value_record(receiver)
                    else:
                        raise Gap("unproven shared value-type receiver ABI")
                next_gp, fp = int(signature.receiver is not None), 0
                for kind in signature.parameters:
                    _, next_gp, fp = abi_registers(lower, kind, next_gp, fp, abi_record(lower, kind))
            except (Gap, ValueError) as error:
                # An unresolved candidate could occupy the context register.
                unsupported = error
                continue
            if gp == next_gp:
                matches.append((spec, slot, gp, signature))
        if unsupported is not None:
            raise Gap("shared call signature outside scalar profile") from unsupported
        if len(matches) != 1:
            raise Gap("shared direct call lacks a unique MethodSpec in its ABI context register")
        return matches[0]

    def void_tail_chain(self, target):
        """Prove no observable effects through a bounded chain of exact native bodies."""
        elf = self.registration.elf
        chain = []
        while len(chain) < 8 and target not in chain and target not in elf.exception_tables:
            code = self.runtime.instructions(target, limit=64)
            if not code or any(op != "nop" and (
                    op != "mov" or not re.fullmatch(
                        r"(?:x(?:[0-9]|1[0-7]), (?:xzr|#-?(?:0x[0-9a-f]+|[0-9]+))"
                        r"|w(?:[0-9]|1[0-7]), (?:wzr|#-?(?:0x[0-9a-f]+|[0-9]+)))", args))
                    for op, args in code[:-1]):
                break
            chain.append(target)
            if code[-1] == ("ret", ""):
                return tuple(chain)
            target = self.runtime.destination(code[-1], "b")
            if target is None:
                break
        return ()

    def leaf(self, target):
        if target in self.registration.elf.exception_tables:
            raise Gap("shared callee has a native exception table")
        code = self.runtime.instructions(target, limit=64)
        # No memory, nested call, or access to stack or callee-saved registers.
        # The lowerer starts without a MethodInfo value and rejects reads of it.
        allowed = {"mov", "movk", "fmov", "add", "sub", "mul", "and", "orr", "eor",
                   "lsl", "lsr", "asr", "cmp", "fcmp", "csel", "cset", "nop",
                   "cbz", "cbnz"}
        scratch = {f"{bank}{n}" for bank in "wx" for n in range(18)}
        scratch.update(f"{bank}{n}" for bank in "sd" for n in (*range(8), *range(16, 32)))
        if (not code or code[-1] != ("ret", "")
                or any(op not in allowed or set(re.findall(r"\b(?:[wxsd]\d+|sp|wsp)\b", args)) - scratch
                       for op, args in code[:-1])):
            raise Gap("shared callee requires RGCTX or a non-scalar leaf")
        return [(target + 4 * i, op, args) for i, (op, args) in enumerate(code)]

    def emit(self, lower, pc, target, contexts, regs, lines, *, frame=None):
        from .lowering import Lowerer

        spec, slot, gp, signature = self.bind(lower, target, contexts)
        kinds, result = signature.parameters, signature.result
        value_this = self.needs_receiver_address(lower.layout, target, signature)
        if value_this and isinstance(result, ByReference):
            from .shared_records import field_result

            field, helper = field_result(self, lower, pc, target, signature, regs, lines, frame=frame)
            lower.call_bindings.append(dict(pc=pc, target=target, methodSpec=spec, metadataSlot=slot,
                                            contextRegister=f"x{gp}", returnedField=field, nullHelper=helper))
            if lower.global_memory and (flags := lower.global_memory.method_spec_guards.get(slot)):
                lower.call_bindings[-1]["metadataGuardFlags"] = sorted(flags)
            return
        record = abi_record(lower, result) if isinstance(result, ClosedReference) else None
        if (value_this or record and not record.hfa and record.size > 16
                or any(isinstance(kind, ByReference) for kind in kinds)):
            if not lower.bindings.open_closure or frame is None or isinstance(result, ByReference):
                raise Gap("unproven shared by-reference call ABI")
            from .open_closure import emit_shared

            emit_shared(self, lower, pc, target, spec, slot, gp, signature, regs, lines, frame=frame)
            return
        proof = dict(pc=pc, target=target, methodSpec=spec, metadataSlot=slot)
        chain = self.void_tail_chain(target) if result == "void" else ()
        # Preserve the existing straight-line scalar binding and its receipt.
        scalar = signature.receiver is None and all(kind in WIDTH for kind in kinds) and (
            result == "void" or result in WIDTH)
        no_effect = bool(chain and (not scalar or len(chain) > 1))
        if no_effect:
            # Materialize the proven empty call in C# so that the caller can
            # be consumed by tools expecting a callable MethodDef.
            kinds = ()
            lower.features.add("shared-void-tail-chain")
            proof.update(contextRegister=f"x{gp}", tailChain=list(chain))
            if lower.global_memory is not None:
                guards = lower.global_memory.method_spec_guards.get(slot)
                if guards:
                    proof["metadataGuardFlags"] = sorted(guards)
        else:
            if signature.receiver is not None:
                kinds = (signature.receiver, *kinds)
            if isinstance(result, ByReference):
                raise Gap("unproven shared by-reference call ABI")
        lower.locals += 1
        prefix = f"GreaShared_{lower.locals}_"
        while any(name.startswith(prefix) for _, name in lower.params):
            prefix += "_"
        params = [(kind, f"{prefix}arg{i}") for i, kind in enumerate(kinds)]
        if no_effect:
            body = ["return;"]
        else:
            try:
                leaf = Lowerer(lower.layout, lower.owner, lower.method, self.leaf(target), {}, (),
                               signature=(result, params), local_prefix=prefix + "v")
                body = leaf.lower_entry()
            except Gap:
                if not lower.bindings.open_closure:
                    raise
                from .open_closure import emit_shared

                lower.locals -= 1
                emit_shared(self, lower, pc, target, spec, slot, gp, signature, regs, lines, frame=frame)
                return
            lower.fields.update(leaf.fields)
            lower.types.update(leaf.types)
            lower.fp_ops.update(leaf.fp_ops)
            if scalar:
                lower.features.add("shared-scalar-call")
            else:
                lower.features.update(leaf.features)
                lower.features.add("shared-typed-leaf")
                proof["contextRegister"] = f"x{gp}"
        args = lower.call_arguments(params, regs)
        name = lower.layout.type_name
        typed = ", ".join(f"{name(kind)} @{param}" for kind, param in params)
        lines.extend([f"{name(result)} {prefix}Invoke({typed})", "{", *("    " + s for s in body), "}"])
        lower.call_result(result, f"{prefix}Invoke({', '.join(args)})", regs, lines)
        lower.call_bindings.append(proof)
