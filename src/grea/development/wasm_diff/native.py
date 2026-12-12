"""Generate typed native entry points over a single projected module."""

import struct

from .binary import I64
from .tools import TARGETS, run
from .vectors import PRIMITIVES

RUNNER = r"""
int main(int argc, char **argv) {
    if (argc != 3) return 2;
    char *end;
    unsigned long method = strtoul(argv[1], &end, 10);
    if (*end) return 2;
    FILE *data = fopen(argv[2], "rb");
    if (!data) return 2;
    size_t count = (size_t)read_word(data, 4);
    Patch *patches = read_patches(data, count);
    fclose(data);
    struct w2c_host host = {
        .patches = patches, .patch_count = count, .scratch = SCRATCH,
        .known = calloc(SCRATCH_BYTES, 1),
    };
    if (!host.known) return 2;
    wasm_rt_init();
    switch (method) {
        DISPATCH
        default: return 2;
    }
    wasm_rt_free();
    for (size_t i = 0; i < count; i++) free(patches[i].data);
    free(patches);
    free(host.known);
    return 0;
}
"""


def instrument(method, host):
    cursor = host["scratchAddress"]
    slots = {}
    params = []
    setup = []
    serial = []
    validations = []
    prints = []

    def allocate(arg, input_):
        nonlocal cursor
        cursor = (cursor + 15) & ~15
        address = cursor
        cursor += arg.layout.size + 16
        slots[arg.label] = (address, arg.layout.size, input_)
        return address

    if method.sret:
        params.append(str(allocate(method.result, False)))
    for index, arg in enumerate(method.arguments):
        if arg.wasm == "pointer":
            address = allocate(arg, arg.mode != "out")
            params.append(str(address))
            if arg.mode != "out":
                setup.append(f"read_exact(stdin, host->memory->data + {address}, {arg.layout.size});")
                serial.append(("buffer", index, arg))
        else:
            kind = "u64" if arg.wasm_type() == I64 else "u32"
            setup.append(f"{kind} arg{index} = ({kind})read_word(stdin, 8);")
            serial.append(("scalar", index, arg))
            params.append(f"arg{index}")
    if method.method_info is not None:
        params.append(str(method.method_info))
    for arg in method.outputs:
        if arg.wasm == "pointer":
            address, size, _ = slots[arg.label]
            mask = "".join(str(x) for x in arg.layout.byte_mask())
            validations.append(f'print_output(host, {address}, {size}, "{mask}");')
            prints.append(f"print_bytes(host->memory->data + {address}, {size});")
        else:
            prints.append(f"print_word(result, {arg.layout.size});")
    stack_address = (cursor + 15) & ~15
    stack_end = host["scratchAddress"] + host["scratchBytes"]
    if stack_address > stack_end:
        raise ValueError("Method value buffers exceed scratch space")
    if host.get("stackGlobal") is None:
        stack_address = stack_end
    slot_defs = ", ".join(f"{{{{{address}, {size}}}, {int(input_)}}}" for address, size, input_ in slots.values())
    args = ", ".join(["instance", *params])
    call = f"w2c_diff_m{method.index}({args});"
    if method.result and not method.sret:
        call = "u64 result = " + call
    init = "\n    ".join(setup)
    output = "\n            ".join([*validations, 'fputs("ok", stdout);', *prints, "putchar('\\n');"])
    source = f"""
static void method{method.index}(struct w2c_host *host) {{
    static const Slot slots[] = {{ {slot_defs or "{{0, 0}, 0}"} }};
    host->slots = slots;
    host->slot_count = {len(slots)};
    host->stack = (Region){{ {stack_address}, {stack_end - stack_address} }};
    size_t count = (size_t)read_word(stdin, 4);
    w2c_diff *instance = malloc(sizeof(*instance));
    if (!instance) exit(2);
    for (size_t sample = 0; sample < count; sample++) {{
        wasm2c_diff_instantiate(instance, host);
        host->memory = w2c_diff_memory(instance);
        memset(host->known, 0, SCRATCH_BYTES);
        for (size_t i = 0; i < host->patch_count; i++) {{
            Patch patch = host->patches[i];
            memcpy(host->memory->data + patch.range.address, patch.data, patch.range.size);
        }}
        for (size_t i = 0; i < host->slot_count; i++)
            if (slots[i].input)
                memset(host->known + (slots[i].range.address - SCRATCH), 1, slots[i].range.size);
        {init}
        host->reason = NULL;
        host->detail = 0;
        host->fuel = 100000;
        int trap = wasm_rt_impl_try();
        if (trap == WASM_RT_TRAP_NONE) {{
            {call}
            {output}
        }} else {{
            printf("trap %u %s\\n", host->detail, host->reason ? host->reason : wasm_rt_strerror(trap));
        }}
        wasm2c_diff_free(instance);
    }}
    free(instance);
}}
"""
    cases = [struct.pack("<I", len(method.samples))]
    for _, values in method.samples:
        for kind, index, arg in serial:
            value = values[index]
            if kind == "scalar":
                _, signed = PRIMITIVES.get(arg.layout.name, (0, False))
                value = int.from_bytes(value, "little", signed=signed)
                value = (value & ((1 << 64) - 1)).to_bytes(8, "little")
            cases.append(value)
    return source, b"".join(cases)


def compile_group(tools, out, projection, methods, patches):
    out.mkdir()
    module = out / "module.wasm"
    module.write_bytes(projection.emit())
    run([tools.wasm2c, "--module-name", "diff", module, "-o", out / "module.c"], out)
    host = projection.host
    scratch = f'#define SCRATCH {host["scratchAddress"]}u\n#define SCRATCH_BYTES {host["scratchBytes"]}u\n'
    source, inputs = [], {}
    for method in methods:
        stub, samples = instrument(method, host)
        source.append(stub)
        inputs[method.index] = samples
    dispatch = "\n        ".join(f"case {m.index}: method{m.index}(&host); break;" for m in methods)
    harness = out / "probe.c"
    harness.write_text(scratch + (TARGETS / "host.c").read_text(encoding="utf-8") +
                       "".join(source) + RUNNER.replace("DISPATCH", dispatch), encoding="utf-8", newline="\n")
    native = out / "probe"
    run([tools.clang, "-std=gnu11", "-O2", "-I", tools.include, "-I", tools.runtime_headers,
         out / "module.c", harness, tools.runtime_library, "-lm", "-o", native], out)
    static_data = out / "memory.bin"
    with static_data.open("wb") as stream:
        stream.write(struct.pack("<I", len(patches)))
        for address, patch in patches:
            stream.write(struct.pack("<II", address, len(patch)))
            stream.write(patch)
    return native, static_data, inputs


def execute(native, static_data, inputs, method, rejections):
    output = run([native, str(method.index), static_data], native.parent,
                 data=inputs[method.index], timeout=45).decode().splitlines()
    if len(output) != len(method.samples):
        raise ValueError("Native probe returned the wrong sample count")
    for line in output:
        mode, _, value = line.partition(" ")
        if mode == "trap":
            detail, _, reason = value.partition(" ")
            if reason == "unsupported operation":
                reason = rejections[int(detail) - 1]
            elif detail != "0":
                reason += f" at {detail}"
            yield None, reason
        elif mode == "ok":
            raw = [bytes.fromhex(item) for item in value.split()]
            if len(raw) != len(method.outputs) or any(len(b) != a.layout.size for a, b in zip(method.outputs, raw)):
                raise ValueError("Native output does not conform to its numeric layout")
            yield [bytes(value if keep else 0 for value, keep in zip(b, a.layout.byte_mask())).hex()
                   for a, b in zip(method.outputs, raw)], None
        else:
            raise ValueError("Invalid native probe output")
