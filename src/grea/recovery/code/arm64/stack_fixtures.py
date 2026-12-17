"""Box field snapshots at reflection boundaries, never a byref-like value."""

from hashlib import sha256

from .closed_values import byref_like
from .layout import ByReference, Gap, method_name


def snapshot(layout, kind, record):
    """Describe a reflection-safe copy of the same named, registered fields."""
    name = layout.type_name(kind)
    mirror = "GreaSnapshot_" + sha256(name.encode()).hexdigest()[:20]
    members = dict.fromkeys(leaf.path[0] for leaf in record.leaves)
    nested = {}
    fields, capture, restore = [], [], []
    for field in members:
        slot = "@" + field.name
        cs = layout.type_name(field.kind)
        read = write = "value." + slot
        if byref_like(layout, field.kind):
            child, declarations = snapshot(layout, field.kind, layout.value_record(field.kind))
            nested.update(declarations)
            cs = child
            read = f"{child}.Capture({read})"
            write = f"{child}.Restore({write})"
        fields.append(f"public {cs} {slot};")
        capture.append(f"{slot} = {read}")
        restore.append(f"{slot} = {write}")
    nested[mirror] = (f"public struct {mirror} {{ {' '.join(fields)} "
                      f"public static {mirror} Capture({name} value) => new {mirror} {{ {', '.join(capture)} }}; "
                      f"public static {name} Restore({mirror} value) => new {name} {{ {', '.join(restore)} }}; }}")
    return mirror, nested


def reflection_adapters(layout, bundles, plan):
    """Call the original generated method with stack-only locals inside the verified copy.

    With no bundles, only bind the plan to adapters compiled earlier. Return
    each adapter's source so that a shared build can check it.
    """
    adapters = {}
    declarations = {}
    for target in plan.get("boundary", {}).get("targets", {}).values():
        for shape in (*target["args"], target["result"]):
            declarations.update(shape.get("record", {}).get("snapshots", {}))
    for mid, binding in plan["methods"].items():
        inputs = binding.get("argumentRecords", {})
        output = binding.get("resultRecord", {})
        buffers = binding.get("pointerBuffers", {})
        records = any("snapshot" in r for r in (*inputs.values(), output))
        if not buffers and not records and not any(
                isinstance(arg, dict) and arg.get("abi") == "byref" for arg in binding.get("args", ())):
            continue
        if binding["nativeNoop"]:
            continue
        method = layout.methods[mid]
        parameters = list(layout.parameters(method, layout.signature_kind))
        stack_refs = {i: kind.element for i, (kind, _) in enumerate(parameters)
                      if isinstance(kind, ByReference) and kind.direction == "ref"
                      and byref_like(layout, kind.element) and isinstance(binding["args"][i], dict)
                      and binding["args"][i]["abi"] == "byref"}
        if not stack_refs and not buffers and not records:
            continue
        params, args, pins, locals_, writes = [], [], [], [], []
        for i, (kind, _) in enumerate(parameters):
            if i in stack_refs:
                # Reflection cannot box a ref struct. Mirror every registered
                # field and copy writes back even when the callee throws.
                owner = stack_refs[i]
                mirror, sources = snapshot(layout, owner, layout.value_record(owner))
                declarations.update(sources)
                shape = binding["args"][i]
                original = shape["type"]
                shape["type"] = original.rsplit(".", 1)[0] + "." + mirror
                for sequence in plan.get("sequences", ()):
                    for step in sequence["steps"]:
                        if step["method"] != mid:
                            continue
                        obj = sequence["objects"][step["args"][i]["object"]]
                        if ("heap" in sequence or obj["type"] not in (original, shape["type"])
                                or obj["fields"].keys() != {leaf["key"] for leaf in shape["members"]}):
                            raise Gap("Stack-only ref requires a complete address fixture")
                        obj["type"] = shape["type"]
                params.append(f"ref {mirror} a{i}")
                locals_.append(f"var local{i} = {mirror}.Restore(a{i});")
                args.append(f"ref local{i}")
                writes.append(f"a{i} = {mirror}.Capture(local{i});")
                continue
            if str(i) in buffers:
                params.append(f"{kind.element}[] a{i}")
                pins.append(f"fixed ({kind.element}* p{i} = a{i})")
                args.append(f"p{i}")
                continue
            record = inputs.get(str(i), {})
            declarations.update(record.get("snapshots", {}))
            cs = record.get("snapshot", layout.type_name(kind))
            params.append(f"{cs} a{i}")
            if "snapshot" in record:
                args.append(f"{cs}.Restore(a{i})")
            else:
                args.append((kind.direction + " " if isinstance(kind, ByReference) else "") + f"a{i}")
        result = layout.signature_kind(method["returnTypeIndex"])
        cs = output.get("snapshot", layout.type_name(result))
        call = f"{method_name(method)}({', '.join(args)})"
        if "snapshot" in output:
            declarations.update(output["snapshots"])
            call = f"{cs}.Capture({call})"
        binding["name"] = f"GreaInvoke_{mid}"
        modifier = "" if binding["instance"] else "static "
        body = f"=> {call};"
        if pins or writes:
            action = "" if result == "void" else "return "
            statement = f"{action}{call};"
            if pins:
                modifier += "unsafe "
                statement = f"{' '.join(pins)} {{ {statement} }}"
            if writes:
                statement = f"{' '.join(locals_)} try {{ {statement} }} finally {{ {' '.join(writes)} }}"
            body = f"{{ {statement} }}"
        adapters[mid] = wrapper = f"        public {modifier}{cs} {binding['name']}({', '.join(params)}) {body}\n".encode()
        if bundles is None:
            continue
        marker = f"        // MethodDef {mid}, ".encode()
        paths = [path for path, content in bundles.items() if marker in content]
        if len(paths) != 1 or bundles[paths[0]].count(marker) != 1:
            raise Gap("Missing unique stack-only entry for differential execution")
        bundles[paths[0]] = bundles[paths[0]].replace(marker, wrapper + marker)
    if declarations and bundles is not None:
        path = "GreaStackSnapshots.cs"
        if path in bundles:
            raise Gap("Conflicting stack-only fixture declarations")
        bundles[path] = ("namespace GreaRecovered.Arm64 {\n" + "\n".join(declarations.values()) + "\n}").encode()
    return adapters
