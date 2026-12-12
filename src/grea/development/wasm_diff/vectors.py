"""Explicit field layouts, method ABI, and reproducible typed input vectors."""

from dataclasses import dataclass
import random

from .binary import I32, I64, Unsupported

PRIMITIVES = {
    "bool": (1, False), "i8": (1, True), "u8": (1, False),
    "i16": (2, True), "u16": (2, False), "i32": (4, True),
    "u32": (4, False), "i64": (8, True), "u64": (8, False),
}


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer in [{low}, {high}]")
    return value


@dataclass(frozen=True)
class Layout:
    name: str
    size: int
    fields: tuple = ()

    def managed(self):
        return dict(type=self.name, size=self.size, fields=[
            dict(name=name, offset=offset, layout=field.managed())
            for name, offset, field in self.fields
        ])

    def scalar(self):
        if self.fields and (self.size not in (4, 8) or sum(self.byte_mask()) != self.size):
            raise Unsupported(f"{self.name} requires pointer or sret ABI")
        return I64 if self.size == 8 else I32

    def byte_mask(self):
        if not self.fields:
            return bytes([1]) * self.size
        mask = bytearray(self.size)
        for _, offset, field in self.fields:
            mask[offset:offset + field.size] = field.byte_mask()
        return bytes(mask)

    def encode(self, value):
        if self.fields:
            if not isinstance(value, dict) or set(value) != {name for name, _, _ in self.fields}:
                raise ValueError(f"Expected exact numeric fields for {self.name}")
            raw = bytearray(self.size)
            for name, offset, field in self.fields:
                raw[offset:offset + field.size] = field.encode(value[name])
            return bytes(raw)
        if self.name == "bool":
            if type(value) is not bool:
                raise ValueError("Expected a JSON boolean")
            return bytes([value])
        _, signed = PRIMITIVES[self.name]
        bits = self.size * 8
        limit = 1 << (bits - signed)
        return integer(value, -limit if signed else 0, limit - 1, self.name).to_bytes(self.size, "little", signed=signed)

    def generate(self, rule, rng):
        if not isinstance(rule, dict):
            raise ValueError("A generator rule must be an object")
        if set(rule) == {"values"} and isinstance(rule["values"], list) and rule["values"]:
            return rng.choice(rule["values"])
        if self.fields:
            if set(rule) != {name for name, _, _ in self.fields}:
                raise ValueError(f"Expected rules for exact fields of {self.name}")
            return {name: field.generate(rule[name], rng) for name, _, field in self.fields}
        if set(rule) == {"min", "max"} and self.name != "bool":
            self.encode(rule["min"])
            self.encode(rule["max"])
            return rng.randint(rule["min"], rule["max"])
        raise ValueError(f"Expected values or a closed integer interval for {self.name}")


class Layouts:
    def __init__(self, definitions):
        self.definitions = definitions
        self.cache = {name: Layout(name, data[0]) for name, data in PRIMITIVES.items()}

    def get(self, name, active=()):
        if name in self.cache:
            return self.cache[name]
        if name not in self.definitions:
            raise Unsupported(f"No numeric value layout for {name}")
        if name in active or len(active) >= 16:
            raise ValueError(f"Cyclic or too deeply nested value layout for {name}")
        spec = self.definitions[name]
        size = integer(spec["size"], 1, 4096, "Layout size")
        fields, used = [], set()
        for field in spec["fields"]:
            field_name = field["name"]
            offset = integer(field["offset"], 0, size - 1, "Field offset")
            layout = self.get(field["type"], (*active, name))
            span = set(range(offset, offset + layout.size))
            if offset + layout.size > size or span & used or any(n == field_name for n, _, _ in fields):
                raise ValueError(f"Duplicate, overlapping or out-of-bounds field in {name}")
            used.update(span)
            fields.append((field_name, offset, layout))
        if not fields:
            raise ValueError(f"No value fields described for {name}")
        self.cache[name] = Layout(name, size, tuple(fields))
        return self.cache[name]


@dataclass(frozen=True)
class Argument:
    layout: Layout
    mode: str
    wasm: str
    label: str

    def wasm_type(self):
        return I32 if self.wasm == "pointer" else self.layout.scalar()

    def managed(self):
        return dict(layout=self.layout.managed(), mode=self.mode)


class Method:
    def __init__(self, spec, binding, layouts, default_seed):
        self.index = binding["metadataMethodIndex"]
        target = spec.get("target", {})
        self.owner = target.get("type", binding["type"].replace("/", "+"))
        self.name = target.get("method", binding["name"])
        self.assembly = target.get("assembly", binding.get("assembly"))
        receiver = spec.get("receiver")
        if receiver is not None and (receiver != self.owner or not layouts.get(receiver).fields):
            raise Unsupported("Receiver must be a described numeric value type matching the target owner")
        self.receiver = Argument(layouts.get(receiver), "this", "pointer", "this") if receiver is not None else None
        self.parameters = []
        for index, row in enumerate(spec["parameters"]):
            mode, wasm = row.get("mode", "value"), row.get("wasm", "scalar")
            if mode not in ("value", "ref", "out", "in") or wasm not in ("scalar", "pointer"):
                raise ValueError("Unsupported parameter mode or WASM ABI")
            if mode != "value" and wasm != "pointer":
                raise ValueError("Reference parameters require pointer ABI")
            layout = layouts.get(row["type"])
            if mode == "value" and wasm == "pointer" and not layout.fields:
                raise Unsupported("Only aggregate by-value parameters can use pointer ABI")
            self.parameters.append(Argument(layout, mode, wasm, f"arg{index}"))
        ret = spec.get("return")
        self.result = None
        if ret is not None:
            wasm = ret.get("wasm", "scalar")
            if wasm not in ("scalar", "sret"):
                raise ValueError("Return ABI must be scalar or sret")
            layout = layouts.get(ret["type"])
            if wasm == "sret" and not layout.fields:
                raise Unsupported("Hidden return storage requires a numeric struct")
            self.result = Argument(layout, "return", "pointer" if wasm == "sret" else "scalar", "return")
        self.method_info = spec.get("methodInfo")
        if self.method_info is not None:
            integer(self.method_info, 0, 0xffffffff, "MethodInfo pointer")
        self.arguments = ([self.receiver] if self.receiver else []) + self.parameters
        self.outputs = ([self.result] if self.result else []) + [
            arg for arg in self.arguments if arg.mode in ("ref", "out", "in", "this")
        ]
        if not self.outputs:
            raise Unsupported("Method has no observable numeric output")
        self.sret = bool(self.result and self.result.wasm == "pointer")
        self.seed = integer(spec.get("seed", default_seed), 0, (1 << 64) - 1, "Seed")
        self.samples = self.make_samples(spec)

    def signature(self):
        parameters = ((I32,) if self.sret else ()) + tuple(arg.wasm_type() for arg in self.arguments)
        if self.method_info is not None:
            parameters += (I32,)
        return parameters, (self.result.wasm_type(),) if self.result and not self.sret else ()

    def make_samples(self, spec):
        explicit = spec.get("samples", [])
        generated = spec.get("generate")
        if not isinstance(explicit, list) or len(explicit) > 4096:
            raise ValueError("Expected a bounded samples array")
        samples = list(explicit)
        if generated is not None:
            count = integer(generated["count"], 1, 4096 - len(samples), "Generated sample count")
            rules = generated["rules"]
            if not isinstance(rules, list) or len(rules) != len(self.arguments):
                raise ValueError("Expected one generator rule per receiver and parameter")
            rng = random.Random(self.seed)
            samples.extend([
                [None if arg.mode == "out" else arg.layout.generate(rule, rng)
                 for arg, rule in zip(self.arguments, rules)]
                for _ in range(count)
            ])
        if not samples:
            raise ValueError("A method requires at least one sample")
        encoded = []
        for sample in samples:
            if not isinstance(sample, list) or len(sample) != len(self.arguments):
                raise ValueError("Sample arity differs from receiver and parameter count")
            values = []
            for arg, value in zip(self.arguments, sample):
                if arg.mode == "out" and value is not None:
                    raise ValueError("Use null for an out parameter")
                values.append(None if arg.mode == "out" else arg.layout.encode(value))
            encoded.append((sample, values))
        return encoded

    def managed(self, indices):
        return dict(owner=self.owner, name=self.name, assembly=self.assembly,
                    receiver=self.receiver.managed() if self.receiver else None,
                    parameters=[arg.managed() for arg in self.parameters],
                    result=self.result.managed() if self.result else None,
                    samples=[[v.hex() if v is not None else None for v in self.samples[i][1]] for i in indices])
