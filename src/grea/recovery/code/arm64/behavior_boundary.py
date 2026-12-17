"""Pin open boundary sites, signatures and deterministic outcomes for both runners."""

from collections import Counter
from functools import cache
import random
import re
from types import SimpleNamespace

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from .address_fixtures import object_type
from .delegate_construction import checked_callback, constructor, constructor_at, delegate_entry, virtual_callback
from .delegate_dispatch import delegate_signature
from .behavior_records import record_description
from .layout import ByReference, ClosedReference, Gap, WIDTH
from .open_closure import Boundary
from .player_aggregates import abi_record
from .player_calls import ScalarCallBindings
from .scalar_stack import parameter_location

EXCEPTIONS = {"InvalidOperationException", "NullReferenceException", "IndexOutOfRangeException", "IOException",
              "ObjectDisposedException", "SocketException", "SecurityException", "CryptographicException",
              "UnauthorizedAccessException"}
OUTCOMES = 16  # Default calls per boundary target and step.
MAX_OUTCOMES = 1024  # A step may script up to this many, e.g. `[{}] * n` for n default outcomes.
MAX_SITES = 4096
MAX_METHODS = 384


class BoundaryCases:
    def __init__(self, cases, observe=()):
        if not isinstance(observe, (list, tuple)) or any(type(mid) is not int for mid in observe):
            raise ValueError("observeCallees must list generated MethodDef indices")
        self.cases = cases
        self.layout = cases.layout
        self.asm = SimpleNamespace(layout=self.layout)
        # Signature registration and ELF proofs depend only on this input.
        # Keep mutable outcomes, sites and target annotations suite-local.
        if not hasattr(cases, "_boundary_bindings"):
            cases._boundary_bindings = ScalarCallBindings(self.layout)
        self.bindings = cases._boundary_bindings
        self.observe = set(observe)
        self.sites, self.targets = {}, {}
        self.interface_sources = {}
        self.concrete_interfaces = {}
        # Never retain another suite's registration, layout or ledger globally.
        self.closure = cache(self.closure)
        self.decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)

    def operand(self, kind, *, direction=None):
        layout = self.layout
        if isinstance(kind, ByReference):
            direction, kind = kind.direction, kind.element
        fields = record_description(layout, kind, in_memory=bool(direction), namespace=self.cases.namespace)
        if fields:
            return dict(kind="record", record=fields, direction=direction)
        if layout.is_ref(kind):
            name = object_type(self.cases, kind)
            shape = "ref:" + name if name else self.cases.operand_kind(kind)
        elif kind == "void":
            shape = kind
        else:
            shape = self.cases.scalar(kind)
        return dict(kind=shape, direction=direction)

    def signature(self, method_id, address, spec, observe, *, virtual=False, framework=False, delegate=None,
                  without_receiver=False, inflated=None):
        layout = self.layout
        method = layout.methods[method_id]
        owner = method["declaringType"]
        receiver = None
        if without_receiver:
            from .unused_receiver import proven_entry

            if observe or spec is not None or not proven_entry(layout, method, address, self.bindings.runtime):
                raise Gap("Missing native proof of an unused receiver")
            named = tuple((kind, f"arg{i}") for i, (kind, _) in enumerate(
                layout.parameters(method, layout.signature_kind)))
            result = layout.signature_kind(method["returnTypeIndex"])
        elif framework:
            from .framework_receivers import FRAMEWORK_REFS, framework_signature

            result, named = framework_signature(layout, method, address)
        elif delegate is not None:
            saved, parameters, result = delegate_signature(layout, delegate)
            if saved["index"] != method_id or observe or spec is not None:
                raise ValueError("Delegate boundary differs from the registered Invoke method")
            named = tuple((kind, f"arg{i}") for i, kind in enumerate(
                (delegate, *(kind for kind, _ in parameters))))
        elif virtual and spec is None and inflated is not None:
            from .interface_dispatch import closed_signature

            parameters, result = closed_signature(layout, inflated, method)
            named = tuple((kind, f"arg{i}") for i, kind in enumerate(
                (inflated, *(kind for kind, _ in parameters))))
        elif virtual and spec is None:
            # The slot stub takes the declaring-class receiver as its first argument.
            named = tuple((kind, f"arg{i}") for i, kind in enumerate(
                (owner, *(kind for kind, _ in layout.parameters(method, layout.signature_kind)))))
            result = layout.signature_kind(method["returnTypeIndex"])
        elif spec is not None:
            saved, _, _ = self.bindings.registration.generic_call(spec, address)
            signature = inflated or self.bindings.shared.signature(address, spec)
            if saved["index"] != method_id or signature is None:
                raise ValueError("MethodSpec does not match the registered call boundary")
            result = signature.result
            named = tuple((kind, f"arg{i}") for i, kind in enumerate(signature.boundary_parameters(layout)))
        else:
            if layout.method_address(method) != address:
                raise ValueError("MethodDef does not match the registered call boundary")
            named = tuple(layout.parameters(method, layout.signature_kind))
            result = layout.signature_kind(method["returnTypeIndex"])
            if not method["flags"] & 16:
                receiver = owner

        gp, fp, stack = int(without_receiver), 0, 0
        operands = []
        if receiver is not None:
            kind = self.operand(receiver, direction=None if layout.is_ref(receiver) else "receiver")
            operands.append(dict(kind, name="this", registers=["x0"], stack=None))
            gp += 1
        for kind, name in named:
            if framework and kind in FRAMEWORK_REFS:
                registers, gp, fp, slot, stack = parameter_location(self.asm, "object", gp, fp, None, stack)
                operands.append(dict(kind="ref:" + kind.removeprefix("global::"), direction=None, name="@" + name,
                                     registers=registers, stack=slot))
                continue
            record = abi_record(self.asm, kind)
            registers, gp, fp, slot, stack = parameter_location(self.asm, kind, gp, fp, record, stack)
            arg = self.operand(kind)
            if arg["kind"] == "record" and not record and not isinstance(kind, ByReference):
                payload = layout.payload(kind)
                if not payload or len(arg["record"]["leaves"]) != 1:
                    raise Gap("Boundary record does not have a proven scalar payload")
                arg["record"]["abi"] = "scalar"
            operands.append(dict(arg, name="@" + name, registers=registers, stack=slot))
        if stack > 512:
            raise Gap("Boundary argument list exceeds the stack fixture budget")
        returns = self.operand(result)
        if returns["kind"] == "record" and not abi_record(self.asm, result):
            if not layout.payload(result) or len(returns["record"]["leaves"]) != 1:
                raise Gap("Boundary record result has no proven scalar payload")
            returns["record"]["abi"] = "scalar"
        return dict(method=method_id, methodSpec=spec, assembly=layout.assembly[owner], observe=observe,
                    args=operands, result=returns, csResult=layout.type_name(result), contextRegister=f"x{gp}")

    def add_site(self, row, call):
        mid, spec = call["method"], call.get("methodSpec")
        virtual = call.get("dispatch") == "open-vtable"
        if virtual:
            from .behavior_dispatch import checked_open_dispatch

            checked_open_dispatch(self.cases, call)
        type_receiver = call.get("typeReceiver", False)
        if type_receiver:
            from .type_dispatch import type_slot

            if (not virtual or spec is not None or "openBoundary" not in call
                    or type_slot(self.layout, call["receiverType"], call["slot"])["index"] != mid):
                raise Gap("Unverified System.Type virtual call")
        framework = call.get("dispatch") == "open-framework"
        if framework and (spec is not None or "openBoundary" not in call):
            raise Gap("Framework boundary requires a direct open MethodDef")
        raised = call.get("raiseType")
        thrown = call["throwType"] if call.get("dispatch") == "terminal-throw" else None
        index = call["signatureTypeIndex"] if call.get("dispatch") == "open-delegate" else None
        unused = call.get("dispatch") == "open-without-receiver"
        if unused and (spec is not None or raised is not None or "openBoundary" not in call
                       or self.layout.method_address(self.layout.methods[mid]) != call["target"]):
            raise Gap("Unused receiver requires a direct open MethodDef")
        callback = call.get("callback") if call.get("dispatch") == "delegate-ctor" else None
        type_index = call["signatureTypeIndex"] if callback is not None else index
        enum = call.get("stackEnum")
        host = call.get("dispatch") == "host-constructor"
        if host:
            from .host_allocation import engine_instance

            method = self.layout.methods[mid]
            owner = method["declaringType"]
            if (spec is not None or "openBoundary" not in call or "unusedArguments" in call
                    or self.cases.unused_arguments.targets.get(call["target"]) != method
                    or method["name"] != ".ctor" or method["flags"] & 0x1c10 != 0x1800
                    or not engine_instance(self.layout, owner)
                    or not any(a.get("runtime") == "objectNew" and a.get("typeIndex") == owner
                               and a["pc"] == call["allocationPc"] and a.get("hostCtorPc") == call["pc"]
                               and a.get("hostConstructor") == mid for a in row["callBindings"])):
                raise ValueError("Unverified host constructor")
        nullable = call.get("dispatch") == "open-nullable-receiver"
        if nullable:
            from .nullable_receiver import nullable_signature

            method = self.layout.methods[mid]
            if (spec is not None or "openBoundary" not in call or "unusedArguments" in call
                    or self.cases.unused_arguments.targets.get(call["target"]) != method
                    or nullable_signature(self.layout, method, call["target"]) is None):
                raise ValueError("Missing nullable receiver proof")
        unused_receiver = call.get("dispatch") == "open-unused-receiver"
        if unused_receiver and (spec is not None or "openBoundary" not in call
                                or 0 not in call.get("unusedArguments", ())):
            raise ValueError("Missing direct receiver proof")
        interface = call["receiverType"] if call.get("dispatch") == "open-interface" else None
        interface_index = call.get("signatureTypeIndex") if interface is not None else None
        rgctx = inflated = None
        if interface_index is not None:
            from .layout import ClosedReference

            inflated = self.layout.signature_kind(interface_index)
            if not isinstance(inflated, ClosedReference) or inflated.definition != interface:
                raise ValueError("Expected an exact closed interface type")
        if call.get("dispatch") == "class-rgctx":
            rgctx = call["rgctxSpec"], call["rgctxSlot"]
            template, body, entry, inflated = self.bindings.shared.context_method(*rgctx)
            if (template != call["rgctxTemplate"] or body != spec or entry != call["target"]
                    or self.bindings.registration.specification(spec)[0] != mid
                    or not any(call["metadataSlot"] in row.get("metadataGuards", {}).get(str(flag), ())
                               for flag in call.get("metadataGuardFlags", ()))):
                raise ValueError("Class RGCTX boundary differs from its registered context")
        virtual_ctor = callback is not None and "callbackSlot" in call
        symbol = call.get("libm")
        test = call.get("typeTest")
        cast, unsupported = call.get("invalidCast"), call.get("notSupported", False)
        root = call.get("objectReceiver")
        key = Boundary(mid, spec, virtual or virtual_ctor, framework=framework or type_receiver, raise_type=raised, delegate=type_index,
                       invalid_cast=cast, not_supported=unsupported, type_test=test, libm=symbol,
                       interface_signature=interface_index,
                       without_receiver=unused, callback=callback,
                       unused_receiver=unused_receiver, rgctx=rgctx, interface=interface, throw_type=thrown,
                       object_receiver=root, nullable_receiver=nullable, stack_enum=enum, host_constructor=host).key
        observe = "openBoundary" not in call
        if not observe and call["openBoundary"] != key:
            raise ValueError("Invalid open boundary key in the recovery ledger")
        pc = call["pc"]
        delegate = self.layout.signature_kind(index) if index is not None else None
        if delegate is not None:
            address = delegate_entry(self.layout, delegate, self.layout.methods[mid])
        elif interface is not None or virtual:
            address = call.get("target")
        else:
            address = call["target"]
        elf = self.layout.elf
        if pc % 4 or not row["rva"] <= pc < row["rva"] + row["byteLength"]:
            raise ValueError("Boundary site lies outside its caller extent")
        offset = elf.offset(pc, 4, executable=True)
        _, _, op, text = next(self.decoder.disasm_lite(elf.data[offset:offset + 4], pc))
        if call.get("dispatch") in ("exact-vtable", "open-vtable", "open-delegate", "class-rgctx", "open-interface"):
            if op not in ("br", "blr"):
                raise ValueError("Boundary site lacks a native indirect branch")
        elif op == "br" and "pc-relative-tail-call" in row.get("features", ()):
            from .indirect_dispatch import pc_relative_entry

            start = max(row["rva"], pc - 8)
            begin = elf.offset(start, pc - start, executable=True)
            prefix = [(a, m, t) for a, _, m, t in self.decoder.disasm_lite(
                elf.data[begin:begin + pc - start], start)]
            if (not prefix or prefix[-1][0] != pc - 4 or pc_relative_entry(prefix, text) != address
                    or spec is not None or self.layout.method_address(self.layout.methods[mid]) != address):
                raise ValueError("Boundary tail branch differs from its registered entry")
        elif op not in ("b", "bl") or int(text.removeprefix("#"), 0) != address:
            raise ValueError("Boundary site does not branch to its pinned native entry")
        if type_receiver and (op != "blr" or "framework-type-virtual" not in row.get("features", ())):
            raise Gap("Missing System.Type virtual branch")
        if framework and self.layout.method_address(self.layout.methods[mid]) != address:
            raise ValueError("Framework call target differs from its registered MethodDef")
        if root is not None:
            from .indirect_dispatch import object_slot

            registered, target = object_slot(self.layout, call["slot"])
            caught = call.get("caughtObject") is True
            if caught and (op != "blr" or target["name"] != "ToString" or target["parameterCount"]
                           or self.layout.signature_kind(target["returnTypeIndex"]) != "string"
                           or not any("payloadRegister" in b.get("exceptionHandler", {})
                                      and b["exceptionHandler"]["continuation"] <= pc < b["exceptionHandler"]["mismatch"]
                                      for b in row.get("callBindings", ()))):
                raise ValueError("Unverified caught object virtual call")
            feature = ("caught-object-virtual-call" if caught else
                       "object-virtual-tail-call" if op == "br" else "object-virtual-call")
            if (not virtual or spec is not None or observe or type(root) is not int or root != registered
                    or root != call["receiverType"] or target["index"] != mid
                    or self.layout.method_address(target) != address or feature not in row.get("features", ())):
                raise ValueError("Unverified System.Object virtual call")
        if symbol is not None:
            from .runtime_math import SIGNATURES, math_import
            from .scalar_eh import unprotected

            if (mid != row["methodIndex"] or observe or op not in ("bl", "b")
                    or set(call) != {"method", "pc", "target", "libm", "openBoundary"}
                    or math_import(elf, address) != symbol
                    or row["rva"] in elf.exception_tables and not unprotected(elf, row["rva"], row["byteLength"], pc)):
                raise ValueError("Unverified imported math boundary")
            result, kinds = SIGNATURES[symbol]
            args = []
            gp = fp = 0
            for i, kind in enumerate(kinds):
                registers, gp, fp, _, _ = parameter_location(self.asm, kind, gp, fp, None, 0)
                args.append(dict(self.operand(kind), name=f"@arg{i}", registers=registers, stack=None))
            self.targets[key] = dict(method=mid, methodSpec=None, assembly=row["assembly"], observe=False,
                                     args=args, result=self.operand(result), csResult=result)
        elif test is not None:
            from .runtime_type_test import type_test_entry
            from .scalar_eh import unprotected

            slot = call["metadataSlot"]
            entry = type_test_entry(self.bindings.runtime, address)
            if (type(test) is not int or mid != row["methodIndex"] or observe or spec is not None
                    or op not in ("bl", "b") or call.get("runtime") != "IsInstance"
                    or entry is None or call.get("implementation") != entry or call["contextRegister"] != "x1"
                    or any(k in call for k in ("dispatch", "raiseType", "invalidCast", "notSupported", "unusedArguments"))
                    or self.layout.globals.direct_slot(slot) != (slot, 1, test)
                    or not any(slot in group for group in row.get("metadataGuards", {}).values())
                    or row["rva"] in elf.exception_tables and not unprotected(elf, row["rva"], row["byteLength"], pc)):
                raise ValueError("Unverified native type test")
            arg = dict(kind="ref:System.Object", name="@arg0", registers=["x0"], direction=None, stack=None)
            self.targets[key] = dict(method=mid, methodSpec=None, assembly=row["assembly"], observe=False,
                                     args=[arg], result=dict(kind="bool", direction=None), csResult="bool")
        elif thrown is not None:
            from .terminal_throw import throw_parameters, throw_proof

            targets = self.cases.unused_arguments.targets
            proof = throw_proof(self.layout, targets, ScalarCallBindings(self.layout, open_closure=True),
                                address, (row["rva"],))
            if (not proof or observe or spec is not None or raised is not None or op != "bl"
                    or pc + 4 != row["rva"] + row["byteLength"] or row["rva"] in elf.exception_tables
                    or targets[address]["index"] != mid or call.get("throwVia") != proof.get("throwVia")
                    or any(call.get(k) != v for k, v in proof.items())):
                raise ValueError("Unverified terminal throw helper")
            owner = self.layout.methods[mid]["declaringType"]
            params = throw_parameters(self.layout, targets[address])
            args = [dict(self.operand(kind), name="@" + name, registers=[f"x{i}"], stack=None)
                    for i, (kind, name) in enumerate(params)]
            self.targets[key] = dict(method=mid, methodSpec=None, assembly=self.layout.assembly[owner],
                                     observe=False, args=args, result=self.operand("void"),
                                     csResult="global::System.Exception", throwType=self.cases.type_name(thrown))
        elif cast is not None or unsupported:
            from .runtime_throws import throw_kind

            slot = call["metadataSlot"]
            kind = "InvalidCastException" if cast is not None else "NotSupportedException"
            register = "x1" if cast is not None else "x0"
            if "resolverPc" in call:
                initialized = (unsupported and call["resolverPc"] == pc - 4 and any(
                    b.get("runtime") == "resolveMetadata" and b["pc"] == pc - 4 and b["metadataSlot"] == slot
                    for b in row.get("callBindings", ())))
            else:
                initialized = any(slot in group for group in row.get("metadataGuards", {}).values())
            expected = (slot, 1, cast) if cast is not None else (slot, 3, mid)
            if (mid != row["methodIndex"] or observe or spec is not None or virtual or op not in ("bl", "b")
                    or unsupported != (cast is None) or call.get("runtime") != kind
                    or "dispatch" in call or raised is not None or "unusedArguments" in call
                    or throw_kind(self.bindings.runtime, address) != kind or call["contextRegister"] != register
                    or self.layout.globals.direct_slot(slot) != expected
                    or not initialized):
                raise ValueError("Unverified diagnostic exception boundary")
            args = [] if unsupported else [dict(kind="ref:System.Object", name="@arg0", registers=["x0"],
                                               direction=None, stack=None)]
            self.targets[key] = dict(method=mid, methodSpec=None, assembly=row["assembly"], observe=False,
                                     args=args, result=dict(kind="void", direction=None),
                                     csResult="global::System.Exception", diagnosticThrow=kind)
        elif callback is not None:
            kind = self.layout.signature_kind(type_index)
            if virtual_ctor:
                from .indirect_dispatch import ENTRY_WIDTH, VTABLE_OFFSET

                owner, number = call["receiverType"], call["callbackSlot"]
                if "metadataSlot" in call or virtual_callback(self.layout, kind, owner, number)["index"] != callback:
                    raise ValueError("Delegate callback differs from the registered virtual slot")
                callback_source = dict(callbackOffset=VTABLE_OFFSET + number * ENTRY_WIDTH,
                                       callbackOwner=self.cases.type_name(owner))
            else:
                slot = call["metadataSlot"]
                checked_callback(self.layout, kind, slot, callback)
                callback_source = dict(contextRegister="x2", metadataSlot=slot)
            if (observe or spec is not None or op != "bl" or call["contextRegister"] != "x2"
                    or constructor(self.layout, kind, address)["index"] != mid
                    or not any(constructor_at(b, pc) and b.get("pc") == call["allocationPc"]
                               and b.get("signatureTypeIndex") == type_index and b.get("runtime") == "objectNew"
                               for b in row["callBindings"])):
                raise ValueError("Unverified delegate constructor boundary")
            args = [dict(self.operand(k), name=f"@arg{i}", registers=[f"x{i}"], stack=None)
                    for i, k in enumerate((kind, "object"))]
            owner = self.layout.methods[mid]["declaringType"]
            self.targets[key] = dict(method=mid, methodSpec=None, assembly=self.layout.assembly[owner],
                                     observe=False, args=args, result=self.operand("void"), csResult="void")
        elif raised is not None:
            from .raise_boundary import raise_dispatch, trace_fields

            slot = call["metadataSlot"]
            dispatch = raise_dispatch(self.bindings.runtime, address)
            fields = trace_fields(self.layout, raised)
            if (dispatch is None or dispatch != call["dispatchTarget"] or mid != row["methodIndex"]
                    or call["contextRegister"] != "x1" or self.layout.globals.direct_slot(slot) != (slot, 3, mid)
                    or not {field.index for field in fields} <= set(row["fields"]) or observe or virtual or spec is not None):
                raise ValueError("Unverified exception dispatch boundary")
            # Execute the native thunk (including its paired store) before
            # intercepting the VM entry. Never intercept the trace reset.
            address = dispatch
            arg = dict(self.operand(raised), name="@arg0", registers=["x0"], stack=None)
            self.targets[key] = dict(method=mid, methodSpec=None, assembly=row["assembly"], observe=False,
                                     args=[arg], result=dict(kind="void", direction=None),
                                     csResult="global::System.Exception", raiseType=raised)
        elif enum is not None:
            from .enum_receiver import enum_signature

            method = self.layout.methods[mid]
            slot = call["metadataSlot"]
            bound = enum_signature(self.layout, method, address, slot)
            if (bound is None or bound[0] != enum or observe or op != "bl" or spec is not None
                    or call.get("dispatch") != "stack-enum" or "unusedArguments" in call
                    or self.cases.unused_arguments.targets.get(address) != method
                    or not any(slot in slots for slots in row.get("metadataGuards", {}).values())):
                raise ValueError("Unverified stack enum receiver")
            _, result, params = bound
            args = [dict(self.operand(k), name="@" + name, registers=[f"x{i}"], stack=None)
                    for i, (k, name) in enumerate(params)]
            args[0]["enumPayload"] = True
            self.targets[key] = dict(method=mid, methodSpec=None, assembly=self.layout.assembly[method["declaringType"]],
                                     observe=False, args=args, result=self.operand(result), csResult=result,
                                     contextRegister=f"x{len(params)}")
        elif key not in self.targets:
            self.targets[key] = self.signature(mid, address, spec, observe, virtual=virtual or interface is not None,
                                               framework=framework, delegate=delegate, without_receiver=unused,
                                               inflated=inflated)
            if type_receiver:
                self.targets[key]["args"][0]["kind"] = "ref:System.Type"
            if root is not None:
                self.targets[key]["args"][0]["kind"] = "ref:System.Object"
            if unused_receiver or nullable or host:
                args = self.targets[key]["args"]
                if not args or args[0]["name"] != "this" or args[0]["direction"]:
                    raise ValueError("Expected a reference receiver")
                for i, arg in enumerate(args):
                    arg["name"] = f"@arg{i}"
        signature = self.targets[key]
        if (signature["method"], signature["methodSpec"]) != (mid, spec):
            raise ValueError("Boundary sites disagree on the registered method")
        if observe != signature["observe"]:
            raise ValueError("A callee cannot be observed and stubbed in the same suite")
        vtable = virtual or call.get("dispatch") == "exact-vtable"
        mode = "shared" if spec is not None and not virtual else "vtable" if vtable else "direct"
        if "unusedArguments" in call:
            # Non-observation is a property of the exact body, across all
            # callers. Recompute it independently of the recovery ledger.
            proof = self.cases.unused_arguments
            if (mode != "direct" or framework or raised is not None
                    or proof.targets.get(address) != self.layout.methods[mid]):
                raise ValueError("Unverified unused argument target")
            for index in call["unusedArguments"]:
                if type(index) is not int or not 0 <= index < len(signature["args"]):
                    raise ValueError("Invalid unused argument index")
                arg = signature["args"][index]
                registers = arg["registers"]
                if arg["stack"] is not None:
                    valid = not registers and proof.proven(address, arg["stack"], bank="stack")
                else:
                    valid = (len(registers) == 1 and registers[0][0] in "wxsd"
                             and proof.proven(address, int(registers[0][1:]),
                                              bank="v" if registers[0][0] in "sd" else "g"))
                # A dead receiver is either defaulted in an explicit static slot,
                # or replaced by `this` in an ordinary instance call.
                aggregate = arg["kind"] == "record" and arg["record"]["abi"] != "scalar"
                if arg["name"] == "this" and index or arg["direction"] or aggregate or not valid:
                    raise ValueError("Native body may observe a defaulted argument")
                arg["unobservable"] = True
        site = dict(key=key, target=address, mode=mode)
        if host:
            if op != "bl" or signature["result"]["kind"] != "void" or len(signature["args"]) > 7:
                raise ValueError("Invalid host constructor ABI")
            site["hostAllocation"] = call["allocationPc"]
        if nullable or enum is not None or host:
            site["zeroContext"] = True
        if enum is not None:
            site.update(stackEnum=self.cases.type_name(enum), stackOffset=call["stackOffset"], metadataSlot=slot)
        if vtable:
            from .indirect_dispatch import ENTRY_WIDTH, VTABLE_OFFSET

            site["vtableOffset"] = VTABLE_OFFSET + call["slot"] * ENTRY_WIDTH
            if virtual:
                site["receiverType"] = call["receiverType"]
                if call.get("stringReceiver"):
                    if root is None:
                        raise ValueError("Missing root slot for string receiver")
                    site["stringReceiver"] = True
                if root is not None and call.get("caughtObject"):
                    from .scalar_catch_paths import exception_entries

                    site["exceptionEntries"] = exception_entries(self.layout, call["slot"], EXCEPTIONS)
        if symbol is not None:
            site.update(mode="libm")
        elif test is not None:
            site.update(mode="type-test", contextRegister="x1", metadataSlot=slot)
        elif cast is not None or unsupported:
            site.update(mode="diagnostic-throw", contextRegister=register, metadataSlot=slot)
        elif callback is not None:
            site.update(mode="delegate-ctor", allocationPc=call["allocationPc"], callback=callback, **callback_source)
            if call.get("unobservedMethodInfo"):
                from .player_constructors import unread_delegate_context

                nonnull = call["nonnullTarget"]
                if type(nonnull) is not bool or not unread_delegate_context(self.layout, address, nonnull, strict=True):
                    raise ValueError("Delegate constructor may observe its hidden context")
                site.update(unobservedMethodInfo=True, nonnullTarget=nonnull)
            # A shared constructor suffix may be reached from several
            # independently verified allocations with different callbacks.
            prior = self.sites.get(str(pc))
            if prior and prior["mode"] == "delegate-ctor" and prior["target"] == address and prior != site:
                if "byAllocation" not in prior:
                    original = prior.copy()
                    prior["byAllocation"] = {str(original["allocationPc"]): original}
                choices = prior["byAllocation"]
                choice = choices.setdefault(str(site["allocationPc"]), site)
                if choice != site:
                    # Two guarded MethodDef slots can meet at one BL. The
                    # live x2, not the allocation alone, selects the callback.
                    if "metadataSlot" not in site or "metadataSlot" not in choice:
                        raise Gap("Conflicting delegate callbacks for a single allocation")
                    if "byCallback" not in choice:
                        choice["byCallback"] = {str(choice["metadataSlot"]): choice.copy()}
                    slots = choice["byCallback"]
                    if slots.setdefault(str(site["metadataSlot"]), site) != site or len(slots) > 16:
                        raise Gap("Conflicting delegate callbacks for a single allocation")
                if len(choices) > 32:
                    raise Gap("Too many delegate allocation predecessors")
                site = prior
        elif interface is not None:
            from .interface_dispatch import checked_interface

            if (observe or spec is not None or op not in ("blr", "br")
                    or op == "blr" and call["lookupPc"] >= call["pc"]
                    or op == "br" and "interface-tail-call" not in row.get("features", ())):
                raise ValueError("Expected an open interface invocation")
            site.update(checked_interface(self, row, call))
            signature["interface"] = site["interface"]
            if "concreteReceiver" in call:
                self.concrete_interfaces.setdefault(call["concreteReceiver"], {})[key] = site["interface"]
            if "sourceInterface" in call:
                source = call["sourceInterface"]
                edges = self.interface_sources.setdefault((key, source), set())
                edges.update(map(tuple, row.get("declaredBases", ())))
        if delegate is not None:
            signature["delegateEntry"] = address
            site["mode"] = "delegate"
        if raised is not None:
            # Several allocation paths may join at the same throw instruction.
            # Only the actual heap allocation can select the concrete boundary.
            choices = self.sites.get(str(pc), {}).get("byType", {})
            site = dict(mode="raise", target=address, contextRegister="x1", metadataSlot=slot, byType=choices)
        elif spec is not None and not virtual:
            slot = call["metadataSlot"]
            if (call["contextRegister"] != signature["contextRegister"]
                    or self.layout.globals.direct_slot(slot) != (slot, 6, rgctx[0] if rgctx else spec)):
                raise ValueError("Shared boundary context differs from its registered slot and ABI")
            site.update(contextRegister=call["contextRegister"], metadataSlot=slot)
            if rgctx:
                site.update(mode="class-rgctx", rgctxSlot=rgctx[1])
                prior = self.sites.get(str(pc))
                if (prior and prior["mode"] == "class-rgctx" and prior["target"] == address
                        and prior["contextRegister"] == site["contextRegister"]):
                    # A shared BLR suffix may serve several proven class
                    # contexts at the same native entry and ABI position.
                    choices = prior.setdefault("contexts", [])
                    if site != {k: v for k, v in prior.items() if k != "contexts"} and site not in choices:
                        if len(choices) >= 31:
                            raise Gap("Too many class RGCTX contexts at a single branch")
                        choices.append(site)
                    site = prior
            elif "methodTable" in call:
                from .metadata_tables import table_site

                if observe or op not in ("b", "bl") or "bounded-relocated-method-table" not in row.get("features", ()):
                    raise Gap("Expected a direct open MethodSpec table boundary")
                choices = self.sites.get(str(pc), {}).get("bySlot", {})
                site = table_site(self.layout, self.decoder, row, call, choices)
        prior = self.sites.get(str(pc))
        # A shared indirect branch may serve several virtual and interface slots.
        # Each lookup was rebound above; native PC and MethodInfo select the entry.
        if (prior and prior != site and (virtual or interface is not None)
                and ("receiverType" in prior or prior["mode"] == "interface")):
            choices = prior.setdefault("alternatives", [])
            if site != {k: v for k, v in prior.items() if k != "alternatives"} and site not in choices:
                if len(choices) >= 31:
                    raise Gap("Too many virtual slots at a single branch")
                choices.append(site)
            site = prior
        if (prior and prior != site and site["mode"] == "shared" and prior["mode"] in ("shared", "shared-choice")
                and address == prior["target"] and site["contextRegister"] == prior["contextRegister"]):
            # Distinct MethodSpecs can converge on the same instruction and
            # native shared body. The actual guarded MethodInfo selects the key.
            slots = prior.get("bySlot")
            if slots is None:
                slots = {str(prior["metadataSlot"]): prior["key"]}
            if slots.setdefault(str(slot), key) != key or len(slots) > 32:
                raise Gap("Ambiguous shared MethodInfo at a single branch")
            site = self.sites[str(pc)] = dict(mode="shared-choice", target=address,
                                              contextRegister=site["contextRegister"], bySlot=slots)
        if self.sites.setdefault(str(pc), site) != site:
            raise Gap("A boundary call site has multiple possible target signatures")
        if raised is not None:
            kind = arg["kind"].removeprefix("ref:")
            if choices.setdefault(kind, key) != key:
                raise Gap("Conflicting VM dispatch for the same allocation type")
        if len(self.sites) > MAX_SITES:
            raise Gap("Boundary suite has too many call sites")
        return key

    def add_class_init(self, call):
        """Bind a guarded or allocation-internal Runtime::ClassInit."""
        from .runtime_boxing import initialization_kind
        from .runtime_class_init import class_initializer

        type_index = call["signatureTypeIndex"]
        kind = initialization_kind(self.layout, type_index)
        concrete = isinstance(kind, int)
        definition = kind if concrete else getattr(kind, "definition", None)
        ctor = class_initializer(self.layout, definition) if definition is not None else None
        if ctor is None:
            raise ValueError("Class initialization boundary has no unique registered .cctor")
        key = Boundary(ctor["index"], class_init=type_index).key
        if isinstance(kind, ClosedReference) and call.get("runtime") == "classInit":
            from .closed_statics import initializer_body

            if (call.get("typeIndex") != definition
                    or call.get("initializerBody") != initializer_body(self.layout, kind, ctor)):
                raise ValueError("Class initialization differs from its closed registration")
        if (call["classInitBoundary"] != key
                or call.get("runtime") not in ("classInit", "objectNew", "box")
                or concrete and (call.get("typeIndex") != definition
                                 or self.layout.types[definition]["byvalTypeIndex"] != type_index)
                or self.layout.globals.direct_slot(call["metadataSlot"]) != (call["metadataSlot"], 1, type_index)):
            raise ValueError("Invalid class initialization boundary in the recovery ledger")
        self.targets.setdefault(key, dict(
            method=ctor["index"], methodSpec=None, assembly=self.layout.assembly[definition], observe=False, args=[],
            result=dict(kind="void", direction=None), csResult="void", contextRegister="x0", classInit=type_index,
            concreteClassInit=concrete or isinstance(kind, ClosedReference),
            classIdentity=self.layout.type_name(kind)))
        return key

    def closure(self, root):
        seen, keys, pending = set(), set(), [root]
        while pending:
            mid = pending.pop()
            if mid in seen:
                continue
            if len(seen) >= MAX_METHODS:
                raise Gap("Boundary call closure exceeds the fixture budget")
            seen.add(mid)
            row = self.cases.rows[mid]
            pending.extend(row.get("callees", ()))
            for call in row.get("callBindings", ()):
                if "arrayPayloadBoundary" in call:
                    from .scalar_unbox import bind_payload

                    key, scalar = bind_payload(self.layout, self.bindings.runtime, row, call)
                    self.targets[key] = dict(method=mid, methodSpec=None, assembly=row["assembly"], observe=False,
                                             args=[dict(kind="ref:System.Object", name="@arg0", registers=["x0"],
                                                        direction=None, stack=None)], arrayPayload=True,
                                             result=self.operand(scalar), csResult=scalar)
                    keys.add(key)
                elif "classInitBoundary" in call:
                    keys.add(self.add_class_init(call))
                elif "openBoundary" in call or ("method" in call and "methodSpec" not in call
                                                and call["method"] in self.observe):
                    keys.add(self.add_site(row, call))
        declared = {Boundary.from_evidence(item).key
                    for item in self.cases.rows[root].get("openCallees", ())}
        if {key for key in keys if not self.targets[key]["observe"]} != declared:
            raise ValueError(f"MethodDef {root} frontier differs from the recovery ledger")
        return keys

    def normalize_value(self, shape, value, objects):
        kind = shape["kind"]
        if kind.startswith("ref:"):
            return self.cases.reference_value(value, kind, objects)
        if kind == "void":
            if value is not None:
                raise ValueError("Void boundary cannot return a value")
            return None
        return self.cases.boundary_value(value, kind, objects, shape.get("record"))

    def random_value(self, shape, objects, rng):
        kind = shape["kind"]
        if kind == "void":
            return None
        if kind == "record":
            return {leaf["key"]: self.random_value(leaf, objects, rng) for leaf in shape["record"]["leaves"]}
        if kind.startswith("ref:"):
            choices = [None]
            for name in objects:
                try:
                    choices.append(self.cases.reference_value(name, kind, objects))
                except ValueError:
                    continue
            return rng.choice(choices)
        bits = rng.getrandbits(1 if kind == "bool" else WIDTH[kind] * 8)
        # Keep random floats finite. Explicit raw fixtures can still exercise
        # NaNs, denormals, infinities and signed zero.
        if kind in ("float", "double"):
            bits &= ~(1 << (30 if kind == "float" else 62))
        return f"{bits:x}"

    def initializer_write(self, boundary, write, heap, objects):
        if not boundary.get("concreteClassInit") or not heap:
            raise ValueError("Static writes require concrete class initialization and a typed heap")
        owner = self.layout.signature_kind(boundary["classInit"])
        name = self.cases.type_name(owner)
        key = write["staticField"]
        fields = heap["statics"].get(name, {}).get("fields", {})
        if not isinstance(key, str) or key not in fields:
            raise ValueError("Static write outside the projected class storage")
        shape = fields[key]
        if shape["kind"] == "reference":
            if isinstance(owner, ClosedReference):
                from .closed_statics import closed_slot

                field, _, _ = closed_slot(self.layout, owner, initialized=True)
                if str(field.index) != key:
                    raise ValueError("Static write differs from the registered closed field")
                shape = dict(shape, managedOwner=object_type(self.cases, owner))
                kind = field.kind
            else:
                kind = self.layout.signature_kind(self.layout.fields[int(key)]["typeIndex"])
            shape = dict(shape, kind=self.cases.operand_kind(kind))
        return dict(staticOwner=name, staticField=key, shape=shape,
                    value=self.normalize_value(shape, write["value"], objects))

    def outcome(self, boundary, scripted, objects, rng, heap=None):
        if (not isinstance(scripted, dict) or not scripted.keys() <= {"return", "exception", "writes", "byref"}
                or scripted.get("exception") not in EXCEPTIONS | {None}):
            raise ValueError("Invalid boundary outcome")
        if "throwType" in boundary:
            if scripted and (set(scripted) != {"exception"} or not scripted["exception"]):
                raise ValueError("Terminal throw helper cannot return")
            return dict(result=None, exception=scripted.get("exception", boundary["throwType"]), writes=[], byref={})
        if boundary.get("arrayPayload"):
            # Typed heap fixtures only admit SZARRAYs, with a null bounds word.
            if scripted:
                raise ValueError("Array unbox cannot be replaced by a scripted outcome")
            return dict(result="0", exception=None, writes=[], byref={})
        if "diagnosticThrow" in boundary:
            if scripted:
                raise ValueError("Diagnostic throw cannot be replaced by a scripted outcome")
            return dict(result=None, exception=boundary["diagnosticThrow"], writes=[], byref={})
        if "raiseType" in boundary:
            if scripted:
                raise ValueError("Exception dispatch cannot be replaced by a scripted outcome")
            return dict(result=None, exception=boundary["args"][0]["kind"].removeprefix("ref:"), writes=[], byref={})
        result = boundary["result"]
        value = (self.normalize_value(result, scripted["return"], objects) if "return" in scripted
                 else self.random_value(result, objects, rng))
        writes = []
        raw_writes, supplied = scripted.get("writes", []), scripted.get("byref", {})
        if not isinstance(raw_writes, list) or not isinstance(supplied, dict):
            raise ValueError("Boundary effects need a writes list and a byref object")
        for write in raw_writes:
            if isinstance(write, dict) and set(write) == {"staticField", "value"}:
                writes.append(self.initializer_write(boundary, write, heap, objects))
                continue
            if not isinstance(write, dict) or set(write) != {"object", "field", "value"}:
                raise ValueError("Boundary write needs an object, field and value")
            field = objects[write["object"]]["fields"][write["field"]]
            new_value = self.normalize_value(field, write["value"], objects)
            writes.append(dict(write, value=new_value))
        byref = {}
        for i, arg in enumerate(boundary["args"]):
            index = str(i)
            if arg["direction"] in ("ref", "out", "receiver") and index in supplied:
                byref[index] = self.normalize_value(arg, supplied[index], objects)
            elif arg["direction"] == "out":
                byref[index] = self.random_value(arg, objects, rng)
        if supplied.keys() - byref.keys():
            raise ValueError("Boundary byref effect does not target a writable parameter")
        return dict(result=value, exception=scripted.get("exception"), writes=writes, byref=byref)

    def interface_fixture(self, obj, keys):
        """Bind a fixture to its own slots and any proven parent slots."""
        from .reference_projection import declared_edge

        layout = self.layout
        owner = obj["owner"]
        identity = obj.get("interfaceIdentity", owner)
        source = owner if identity == owner else layout.signature_kind(int(identity.split("_S")[1]))
        contracts = set()
        for key in keys:
            target = self.targets[key]
            if "interface" not in target:
                continue
            contract = target["interface"]
            if contract != identity:
                edges = self.interface_sources.get((key, layout.type_name(source)))
                if not edges:
                    continue
                parent = contract if isinstance(contract, int) else layout.signature_kind(int(contract.split("_S")[1]))
                edge = declared_edge(layout, source, parent, True)
                if edge is None or (owner, layout.type_name(edge)) not in edges:
                    raise Gap("Unproven inherited interface fixture")
                target.setdefault("interfaceFixtures", {})[str(identity)] = object_type(self.cases, source)
            contracts.add(contract)
        # An interface can be passed through or compared without invoking
        # a slot. Declare its CLR identity but authorize no dispatch in that case.
        obj.update(type=f"GreaInterfaceFixture_T{identity}", interfaceTargets=sorted(contracts, key=str))
        return str(identity), object_type(self.cases, source)

    def apply(self, sequences, seed):
        fixture_types = {}
        rng = random.Random(seed)
        cases = Counter()
        for sequence in sequences:
            for step in sequence["steps"]:
                mid = step["method"]
                keys = self.closure(mid)
                overrides = step.pop("boundaryOutcomes", {})
                if not isinstance(overrides, dict) or overrides.keys() - keys:
                    raise ValueError("Boundary outcome names a callee outside this method's frontier")
                step["boundaries"] = {}
                for key in sorted(keys):
                    target = self.targets[key]
                    if "delegateEntry" in target:
                        expected = target["args"][0]["kind"].removeprefix("ref:")
                        for obj in sequence["objects"].values():
                            if obj["type"] == expected:
                                if obj["fields"] or obj.setdefault("delegateEntry", target["delegateEntry"]) != target["delegateEntry"]:
                                    raise Gap("Conflicting delegate fixture storage")
                    if target["observe"]:
                        if key in overrides:
                            raise ValueError("Observed closed callees cannot receive stub outcomes")
                        continue
                    scripted = overrides.get(key, [])
                    if not isinstance(scripted, list) or len(scripted) > MAX_OUTCOMES:
                        raise ValueError("Expected a bounded sequence of boundary outcomes")
                    outcomes = scripted + [{} for _ in range(OUTCOMES - len(scripted))]
                    step["boundaries"][key] = [
                        self.outcome(target, item, sequence["objects"], rng, sequence.get("heap")) for item in outcomes]
                if step["boundaries"]:
                    cases[mid] += 1
            keys = {key for step in sequence["steps"] for key in step["boundaries"]}
            for obj in sequence["objects"].values():
                if "interfaceLookup" not in obj:
                    continue
                identity, name = self.interface_fixture(obj, keys)
                fixture_types[identity] = name
                if "heap" in sequence:
                    sequence["heap"]["types"][obj["type"]] = dict(fields={}, size=16)
            if "interfaceLookup" in sequence:
                for owner, targets in self.concrete_interfaces.items():
                    contracts = {targets[key] for key in targets.keys() & keys}
                    if not contracts:
                        continue
                    spec = dict(interfaceLookup=sequence["interfaceLookup"],
                                interfaceTargets=sorted(contracts, key=str))
                    if "heap" in sequence:
                        heap, name = sequence["heap"], self.cases.type_name(owner)
                        if name in heap["types"]:
                            heap.setdefault("interfaceClasses", {})[name] = spec
                    else:
                        for obj in sequence["objects"].values():
                            if obj.get("owner") == owner:
                                obj.update(spec)
        # Hook only real addresses from registered receiver tables. An abstract
        # declaration with no live instance has no callable native entry.
        for pc, first in self.sites.items():
            for site in (first, *first.get("alternatives", ())):
                if "receiverType" not in site:
                    continue
                offset = str(site["vtableOffset"])
                if "exceptionEntries" in site:
                    site["entries"] = site["exceptionEntries"]
                    continue
                entries = {}
                for sequence in sequences:
                    if not any(site["key"] in step["boundaries"] for step in sequence["steps"]):
                        continue
                    if "heap" in sequence:
                        entries.update(sequence["heap"]["virtualEntries"].get(pc, {}).get(site["key"], {}))
                    else:
                        for name, table in sequence.get("vtables", {}).items():
                            obj = sequence["objects"][name]
                            if site.get("stringReceiver"):
                                if offset in table and obj.get("kind") == "string":
                                    entries[obj["type"]] = table[offset]
                            elif offset in table and "owner" in obj and site["receiverType"] in self.cases.receiver_owners(obj["owner"]):
                                entries[obj["type"]] = table[offset]
                site["entries"] = entries
        if any(count < 3 for count in cases.values()):
            raise ValueError("Each open MethodDef requires at least three boundary input cases")
        if not self.observe <= {target["method"] for target in self.targets.values() if target["observe"]}:
            raise ValueError("Each observed MethodDef must be reached by a selected call closure")
        if any(step["method"] in self.observe for sequence in sequences for step in sequence["steps"]):
            raise ValueError("An observed callee cannot also be a top-level method in the suite")
        return dict(sites=self.sites, targets=self.targets, fixtureTypes=fixture_types)


_STUB = re.compile(r'( +)throw new global::System\.NotImplementedException\("((?:ObjectVirtual|FrameworkVirtual|Virtual|Framework|WithoutReceiver|UnusedReceiver|NullableReceiver|HostConstructor|Throw)?Method(?:Def|Spec)_\d+|InterfaceMethodDef_\d+(?:_T\d+)?|MethodSpec_\d+_C\d+_S\d+|StackEnum_T\d+_M\d+|DelegateInvoke_T\d+|(?:Virtual)?DelegateCtor_T\d+_M\d+_M\d+|ClassInit_T\d+|(?:RaiseException|InvalidCast|IsInstance|UnboxArray)_T\d+_M\d+|Libm_[a-z0-9]+_M\d+|NotSupported_M\d+)"\);')
_METHOD = re.compile(r" {8}// MethodDef (\d+), .*")


def instrument(bundles, targets, *, fixture_types=None):
    """Insert recorder calls into the verified source copy used by .NET."""
    observed = {target["method"]: key for key, target in targets.items() if target["observe"]}
    found = set()
    output = {}
    for path, content in bundles.items():
        source, insert = [], None
        cleanup = False
        caught = None
        for line in content.decode("utf-8").splitlines(keepends=True):
            # A selected runtime declaration is itself the open boundary.
            runtime = re.fullmatch(r"        \[global::System\..+?\] (public (?:unsafe )?(?:static )?)extern (.+_M(\d+)\(.*\));\n", line)
            if runtime:
                key = "MethodDef_" + runtime[3]
                if key in targets and not targets[key]["observe"]:
                    found.add(key)
                    source.append(f"        {runtime[1]}{runtime[2]}\n        {{\n")
                    source.extend("            " + statement + "\n" for statement in stub_body(key, targets[key]))
                    source.append("        }\n")
                    continue
            query = re.fullmatch(r'            throw new global::System\.NotImplementedException\("ClassReady_T(\d+)"\);\n', line)
            if query and (key := "ClassInit_T" + query[1]) in targets and targets[key].get("concreteClassInit"):
                source.append(f'            return global::Trace.ClassReady("{key}");\n')
                continue
            match = _STUB.fullmatch(line.rstrip("\n"))
            if match and match[2] in targets and not targets[match[2]]["observe"]:
                key = match[2]
                found.add(key)
                source.extend(match[1] + statement + "\n" for statement in stub_body(key, targets[key]))
                continue
            method = _METHOD.fullmatch(line.rstrip("\n"))
            if method and int(method[1]) in observed:
                insert = observed[int(method[1])]
            source.append(line)
            if cleanup and line.strip() == "{":
                source.append(" " * (len(line) - len(line.lstrip()) + 4) + "global::Trace.RecordCleanup();\n")
            if caught and line.strip() == "{":
                indent = " " * (len(line) - len(line.lstrip()) + 4)
                source.append(f"{indent}global::Trace.RecordCaught({caught[1]});\n")
            caught = re.fullmatch(r"catch \(global::[\w.]+ (\w+)\)", line.strip())
            cleanup = line.strip() == "finally"
            if insert is not None and line == "            {\n":
                target = targets[insert]
                source.append(f'                global::Trace.BeginBoundary("{insert}", {arguments(target)});\n')
                found.add(insert)
                insert = None
        output[path] = "".join(source).encode("utf-8")
    if found != targets.keys():
        raise ValueError(f"Boundary stubs or observed bodies are absent from the source: {sorted(targets.keys() - found)}")
    interfaces = {str(target["interface"]): target["args"][0]["kind"].removeprefix("ref:")
                  for target in targets.values() if "interface" in target}
    for target in targets.values():
        interfaces.update(target.get("interfaceFixtures", {}))
    interfaces.update(fixture_types or {})
    if interfaces:
        output["GreaInterfaceFixtures.cs"] = "".join(
            f"sealed class GreaInterfaceFixture_T{owner} : global::{name} {{ }}\n"
            for owner, name in sorted(interfaces.items(), key=lambda pair: str(pair[0]))).encode()
    return output


def arguments(target):
    values = []
    for arg in target["args"]:
        value = "null" if arg["direction"] == "out" else arg["name"]
        if mirror := arg.get("record", {}).get("snapshot"):
            value = f"{mirror}.Capture({value})"
        values.append(value)
    return "new object[] { " + ", ".join(values) + " }"


def stub_body(key, target):
    if target.get("concreteClassInit"):
        return [f'global::Trace.EnsureClassInitialized("{key}");']
    # C# identifiers from metadata may collide with generated locals.
    names = {arg["name"].lstrip("@") for arg in target["args"]}
    outcome = "greaOutcome"
    while outcome in names:
        outcome += "_"
    lines = [f'var {outcome} = global::Trace.BeginBoundary("{key}", {arguments(target)});']
    for i, arg in enumerate(target["args"]):
        if arg["direction"] in ("ref", "out", "receiver"):
            helper = "ApplyBoundaryOut" if arg["direction"] == "out" else "ApplyBoundaryRef"
            modifier = "out" if arg["direction"] == "out" else "ref"
            lines.append(f"global::Trace.{helper}({outcome}, {i}, {modifier} {arg['name']});")
    if target["csResult"] == "void":
        lines.append(f"global::Trace.EndBoundary({outcome});")
    elif mirror := target.get("result", {}).get("record", {}).get("snapshot"):
        lines.append(f"return {mirror}.Restore(global::Trace.EndBoundary<{mirror}>({outcome}));")
    else:
        lines.append(f"return global::Trace.EndBoundary<{target['csResult']}>({outcome});")
    return lines
