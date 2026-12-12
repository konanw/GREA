"""Bind MethodSpec operands to proven AAPCS64 shared bodies."""

from dataclasses import dataclass
from functools import lru_cache
import re
import struct

from .layout import ByReference, ClosedReference, Gap, WIDTH
from .player_aggregates import abi_record, abi_registers


@dataclass(frozen=True)
class SharedSignature:
    receiver: object
    parameters: tuple
    result: object


class SharedCalls:
    def __init__(self, registration, runtime):
        self.registration = registration
        self.runtime = runtime
        self.signature = lru_cache(maxsize=8192)(self.signature)
        self.void_tail_chain = lru_cache(maxsize=1024)(self.void_tail_chain)

    def signature(self, target, spec):
        from .player_calls import method_type

        registration = self.registration
        layout = registration.layout
        try:
            method, owner_args, method_args = registration.generic_call(spec, target)
        except (Gap, ValueError):
            return None
        owner = method["declaringType"]
        if (method["flags"] & 0x2400 or method["implementationFlags"] & 3
                or bool(owner_args) != (layout.types[owner]["genericContainerIndex"] >= 0)
                or bool(method_args) != (method["genericContainerIndex"] >= 0)
                or not (owner_args or method_args)):
            return None
        closed = ClosedReference(owner, owner_args) if owner_args else None
        if closed and len(registration.generic_parameters(owner)[1]) != len(owner_args):
            raise Gap("shared call has an invalid generic owner arity")
        if method_args:
            start, size = layout.tables[14]
            container = method["genericContainerIndex"]
            if not 0 <= container < size // 16:
                raise Gap("shared call lacks a registered method container")
            definition, arity, is_method, _ = struct.unpack_from("<4i", layout.raw, start + 16 * container)
            if (definition, arity, is_method) != (method["index"], len(method_args), 1):
                raise Gap("shared call has an invalid generic method arity")

        def resolve(index):
            return registration.generic_type(index, closed, resolve_method)

        def resolve_method(index):
            return method_type(layout, method, method_args, index)

        receiver = None if method["flags"] & 16 else closed or owner
        return SharedSignature(receiver, tuple(kind for kind, _ in layout.parameters(method, resolve)),
                               resolve(method["returnTypeIndex"]))

    def bind(self, lower, target, contexts):
        matches, unsupported = [], None
        for gp, spec, slot in contexts:
            try:
                signature = self.signature(target, spec)
                if signature is None:
                    continue
                if signature.receiver is not None and not lower.layout.is_ref(signature.receiver):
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

    def emit(self, lower, pc, target, contexts, regs, lines):
        from .lowering import Lowerer

        spec, slot, gp, signature = self.bind(lower, target, contexts)
        kinds, result = signature.parameters, signature.result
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
            if any(isinstance(kind, ByReference) for kind in (*kinds, result)):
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
                emit_shared(self, lower, pc, target, spec, slot, gp, signature, regs, lines)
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
