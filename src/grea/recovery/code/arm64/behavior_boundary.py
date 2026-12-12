"""Pin open boundary sites, signatures and deterministic outcomes for both runners."""

from collections import Counter
from functools import cache
import random
import re
from types import SimpleNamespace

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs

from .address_fixtures import object_type
from .behavior_records import record_description
from .layout import ByReference, Gap, WIDTH
from .open_closure import Boundary
from .player_aggregates import abi_record
from .player_calls import ScalarCallBindings
from .scalar_stack import parameter_location

EXCEPTIONS = {"InvalidOperationException", "NullReferenceException", "IndexOutOfRangeException"}
OUTCOMES = 16
MAX_SITES = 4096
MAX_METHODS = 256


class BoundaryCases:
    def __init__(self, cases, observe=()):
        if not isinstance(observe, (list, tuple)) or any(type(mid) is not int for mid in observe):
            raise ValueError("observeCallees must list generated MethodDef indices")
        self.cases = cases
        self.layout = cases.layout
        self.asm = SimpleNamespace(layout=self.layout)
        self.bindings = ScalarCallBindings(self.layout)
        self.observe = set(observe)
        self.sites, self.targets = {}, {}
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

    def signature(self, method_id, address, spec, observe):
        layout = self.layout
        method = layout.methods[method_id]
        owner = method["declaringType"]
        receiver = None
        if spec is not None:
            saved, _, _ = self.bindings.registration.generic_call(spec, address)
            signature = self.bindings.shared.signature(address, spec)
            if saved["index"] != method_id or signature is None:
                raise ValueError("MethodSpec does not match the registered call boundary")
            kinds = signature.parameters
            result = signature.result
            named = tuple((kind, f"arg{i}") for i, kind in enumerate(
                kinds if signature.receiver is None else (signature.receiver, *kinds)))
        else:
            if layout.method_address(method) != address:
                raise ValueError("MethodDef does not match the registered call boundary")
            named = tuple(layout.parameters(method, layout.signature_kind))
            result = layout.signature_kind(method["returnTypeIndex"])
            if not method["flags"] & 16:
                receiver = owner

        gp = fp = stack = 0
        operands = []
        if receiver is not None:
            kind = self.operand(receiver, direction=None if layout.is_ref(receiver) else "receiver")
            operands.append(dict(kind, name="this", registers=["x0"], stack=None))
            gp += 1
        for kind, name in named:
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
        key = Boundary(mid, spec).key
        observe = "openBoundary" not in call
        if not observe and call["openBoundary"] != key:
            raise ValueError("Invalid open boundary key in the recovery ledger")
        pc, address = call["pc"], call["target"]
        elf = self.layout.elf
        if pc % 4 or not row["rva"] <= pc < row["rva"] + row["byteLength"]:
            raise ValueError("Boundary site lies outside its caller extent")
        offset = elf.offset(pc, 4, executable=True)
        _, _, op, text = next(self.decoder.disasm_lite(elf.data[offset:offset + 4], pc))
        if call.get("dispatch") == "exact-vtable":
            if op not in ("br", "blr"):
                raise ValueError("Boundary vtable site lacks a native indirect branch")
        elif op not in ("b", "bl") or int(text.removeprefix("#"), 0) != address:
            raise ValueError("Boundary site does not branch to its pinned native entry")
        if key not in self.targets:
            self.targets[key] = self.signature(mid, address, spec, observe)
        signature = self.targets[key]
        if observe != signature["observe"]:
            raise ValueError("A callee cannot be observed and stubbed in the same suite")
        mode = "shared" if spec is not None else "vtable" if call.get("dispatch") else "direct"
        site = dict(key=key, target=address, mode=mode)
        if spec is not None:
            slot = call["metadataSlot"]
            if (call["contextRegister"] != signature["contextRegister"]
                    or self.layout.globals.direct_slot(slot) != (slot, 6, spec)):
                raise ValueError("Shared boundary context differs from its registered slot and ABI")
            site.update(contextRegister=call["contextRegister"], metadataSlot=slot)
        if self.sites.setdefault(str(pc), site) != site:
            raise Gap("A boundary call site has multiple possible target signatures")
        if len(self.sites) > MAX_SITES:
            raise Gap("Boundary suite has too many call sites")
        return key

    @cache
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
                if "openBoundary" in call or ("method" in call and "methodSpec" not in call
                                              and call["method"] in self.observe):
                    keys.add(self.add_site(row, call))
        declared = {Boundary(item["methodIndex"], item.get("methodSpec")).key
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

    def outcome(self, boundary, scripted, objects, rng):
        if (not isinstance(scripted, dict) or not scripted.keys() <= {"return", "exception", "writes", "byref"}
                or scripted.get("exception") not in EXCEPTIONS | {None}):
            raise ValueError("Invalid boundary outcome")
        result = boundary["result"]
        value = (self.normalize_value(result, scripted["return"], objects) if "return" in scripted
                 else self.random_value(result, objects, rng))
        writes = []
        raw_writes, supplied = scripted.get("writes", []), scripted.get("byref", {})
        if not isinstance(raw_writes, list) or not isinstance(supplied, dict):
            raise ValueError("Boundary effects need a writes list and a byref object")
        for write in raw_writes:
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

    def apply(self, sequences, seed):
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
                    if target["observe"]:
                        if key in overrides:
                            raise ValueError("Observed closed callees cannot receive stub outcomes")
                        continue
                    scripted = overrides.get(key, [])
                    if not isinstance(scripted, list) or len(scripted) > OUTCOMES:
                        raise ValueError("Expected a bounded sequence of boundary outcomes")
                    outcomes = scripted + [{} for _ in range(OUTCOMES - len(scripted))]
                    step["boundaries"][key] = [self.outcome(target, item, sequence["objects"], rng) for item in outcomes]
                if step["boundaries"]:
                    cases[mid] += 1
        if any(count < 3 for count in cases.values()):
            raise ValueError("Each open MethodDef requires at least three boundary input cases")
        if not self.observe <= {target["method"] for target in self.targets.values() if target["observe"]}:
            raise ValueError("Each observed MethodDef must be reached by a selected call closure")
        if any(step["method"] in self.observe for sequence in sequences for step in sequence["steps"]):
            raise ValueError("An observed callee cannot also be a top-level method in the suite")
        return dict(sites=self.sites, targets=self.targets)


_STUB = re.compile(r'( +)throw new global::System\.NotImplementedException\("(Method(?:Def|Spec)_\d+)"\);')
_METHOD = re.compile(r" {8}// MethodDef (\d+), .*")


def instrument(bundles, targets):
    """Insert recorder calls into the verified source copy used by .NET."""
    observed = {target["method"]: key for key, target in targets.items() if target["observe"]}
    found = set()
    output = {}
    for path, content in bundles.items():
        source, insert = [], None
        for line in content.decode("utf-8").splitlines(keepends=True):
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
            if insert is not None and line == "            {\n":
                target = targets[insert]
                source.append(f'                global::Trace.BeginBoundary("{insert}", {arguments(target)});\n')
                found.add(insert)
                insert = None
        output[path] = "".join(source).encode("utf-8")
    if found != targets.keys():
        raise ValueError(f"Boundary stubs or observed bodies are absent from the source: {sorted(targets.keys() - found)}")
    return output


def arguments(target):
    values = ["null" if arg["direction"] == "out" else arg["name"] for arg in target["args"]]
    return "new object[] { " + ", ".join(values) + " }"


def stub_body(key, target):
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
    else:
        lines.append(f"return global::Trace.EndBoundary<{target['csResult']}>({outcome});")
    return lines
