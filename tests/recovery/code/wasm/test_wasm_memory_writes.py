from hashlib import sha256
import json
import subprocess

import pytest

from grea.host.provider_tools import node_executable
from grea.recovery.code.wasm.wasm_code_sources import _scan_wasm
from grea.recovery.code.wasm.wasm_host_memory import copy_bindings
from grea.recovery.code.wasm.wasm_inspection import leb
from grea.recovery.code.wasm.wasm_memory_writes import body_writes, trace
from recovery.code.wasm.test_wasm_forwarders import c
from recovery.test_wasm_code_sources import section

COPY = dict(params=[0x7f]*3, results=[])
NO_ARGUMENTS = dict(params=[], results=[])


def test_stack_operands_capture_bounded_writes_and_widen_at_a_merge():
    # Unknown index confined to 0..7, followed by an i32 addition and a memarg.
    masked = b'\x00\x20\x00' + c(7) + b'\x71' + c(64) + b'\x6a' + c(0xff) + b'\x36\x02\x08\x0b'
    signature = dict(params=[0x7f], results=[])
    (_, operation, write), = body_writes(masked, signature, {}, {})
    assert (operation, write.bounds, write.payload) == ('store32', (72, 83), 'ff000000')
    assert write.relation(83, 87) == 'disjoint'
    assert write.relation(78, 82) == 'unresolved'

    # A conditional assignment can select an overlapping destination. The
    # value before the branch cannot establish a disjoint write after it.
    branch = (b'\x01\x01\x7f' + c(24) + b'\x21\x01\x20\x00\x04\x40' + c(80)
              + b'\x21\x01\x0b\x20\x01' + c(9) + b'\x3a\x00\x00\x0b')
    (_, _, write), = body_writes(branch, signature, {}, {})
    assert write.relation(80, 81) == 'unresolved'

    overflowing = b'\x00' + c(-1) + c(5) + b'\x36\x02\x03\x0b'
    (_, _, write), = body_writes(overflowing, NO_ARGUMENTS, {}, {})
    assert write.bounds == (2**32+2, 2**32+6)  # Effective memarg does not wrap.
    assert write.relation(0, 8) == 'disjoint'


def test_bulk_writes_keep_byte_length_source_and_fill_value():
    arguments = c(60) + c(20) + c(8)
    body = b'\x00' + arguments + b'\xfc\x0a\x00\x00' + arguments + b'\xfc\x0b\x00'
    body += arguments + b'\xfc\x08\x05\x00\x0b'
    effects = {name: effect for _, name, effect in body_writes(body, NO_ARGUMENTS, {}, {})}
    for name in ('memory.copy', 'memory.fill', 'memory.init'):
        assert effects[name].bounds == (60, 68)
        assert effects[name].relation(64, 70) == 'overlap-if-reached'
        assert effects[name].relation(68, 70) == 'disjoint'
    assert effects['memory.copy'].source.low == effects['memory.init'].source.low == 20
    assert effects['memory.fill'].payload == '14'


def module_for_copies():
    forward = b'\x00\x20\x02' + c(8) + b'\x4f\x04\x40\x20\x00\x20\x01\x20\x02\x10\x00\x0b\x0b'
    # A changed length is a different effect and must not use the forwarder contract.
    changed = forward.replace(b'\x20\x02\x10\x00', b'\x20\x02\x41\x01\x6a\x10\x00')
    def invoke(dest, size):
        return b'\x00' + c(dest) + c(4) + c(size) + b'\x10\x01\x0b'
    functions = [forward, changed, invoke(61, 4), invoke(61, 8), invoke(20, 8),
                 invoke(-3, 8), b'\x00\x20\x00' + c(4) + c(8) + b'\x10\x01\x0b']
    code = leb(len(functions)) + b''.join(leb(len(body))+body for body in functions)
    exports = [(b'small', 3), (b'overlap', 4), (b'disjoint', 5), (b'relative', 6)]
    exported = leb(len(exports)) + b''.join(leb(len(name)) + name + bytes((0, fn)) for name, fn in exports)
    return (b'\x00asm\x01\x00\x00\x00' + section(1, b'\x03\x60\x03\x7f\x7f\x7f\x00\x60\x00\x00\x60\x01\x7f\x00')
            + section(2, b'\x01\x03env\x04copy\x00\x00') + section(3, b'\x07\x00\x00\x01\x01\x01\x01\x02')
            + section(7, exported) + section(10, code))


def test_guarded_host_footprints_are_bound_at_calls_and_match_the_runtime(tmp_path):
    raw = module_for_copies()
    imports, types = {}, {}
    rows, _, _ = _scan_wasm(raw, function_imports=imports, type_signatures=types)
    functions = {row['functionIndex']:row for row in rows}
    report = trace({'shard':functions}, {'shard':raw}, {'shard':imports}, {'shard':types},
                   64, 4, host_copies={('env','copy')}, memory=(65536,65536))
    scanned = report['shards']['shard']
    assert not scanned['unparsedFunctions']
    wrapper, = scanned['hostCopyForwarders']
    assert wrapper == dict(functionIndex=1, bodySha256=functions[1]['sha256'], hostImport=0, minimumLength=8)
    assert scanned['counts']['host-copy-via-forwarder'] == {'overlap-if-reached':1, 'disjoint':2, 'empty':1, 'unresolved':1}
    examples = scanned['examples']
    candidate, = examples['host-copy-via-forwarder/overlap-if-reached']
    assert candidate['functionIndex'] == 4 and raw[candidate['sourceOffset']] == 0x10
    assert candidate['destination'] == [61,61] and candidate['length'] == [8,8] and candidate['copySource'] == [4,4]
    relative = next(site for site in examples['host-copy-via-forwarder/disjoint'] if site['functionIndex']==6)
    assert relative['destination'] == [65533,65533] and relative['length'] == [3,3]

    node = node_executable()
    if not node:
        pytest.skip('Node.js unavailable for executing the synthetic fixture')
    module = tmp_path / 'copy.wasm'
    module.write_bytes(raw)
    script = '''const fs = require('node:fs');
const view = new Uint8Array(new WebAssembly.Memory({initial:1}).buffer);
const source = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const i = new WebAssembly.Instance(source, {env:{copy(d,s,n){view.copyWithin(d,s,s+n);}}});
const touched = name => {
  view.fill(0);
  view.fill(9,4,12);
  i.exports[name]();
  return Array.from(view.entries()).filter(([at,v])=>v && (at<4 || at>=12)).map(([at])=>at);
};
console.log(JSON.stringify(['small','overlap','disjoint','relative'].map(touched)));'''
    observed = json.loads(subprocess.check_output([node, '-e', script, str(module)]))
    assert observed == [[], list(range(61,69)), list(range(20,28)), list(range(65533,65536))]


def test_pinned_loader_links_view_writes_without_evaluating_javascript(tmp_path):
    if not node_executable():
        pytest.skip('Node.js unavailable for static parsing')
    script = '''throw new Error("do not execute ☃");
let heap, words, memory;
function resize(buffer) { Module.heap = heap = new Uint8Array(buffer); words = new Uint32Array(buffer); }
function ready(instance) { resize((memory = instance.exports.linear).buffer); }
function copy(d,s,n) { heap.copyWithin(d,s,s+n); }
const imports = { transfer:copy };
function load(bytes) { const edge = { env:imports }; return WebAssembly.instantiate(bytes,edge); }
function write(i) { heap[17] = 9; words[i]++; Module.heap.set([11,22],60); }'''
    path = tmp_path / 'loader.js'
    path.write_text(script)
    raw = path.read_bytes()
    pin = sha256(raw).hexdigest()
    proof = copy_bindings(path, pin, 'linear')
    binding, = proof['bindings']
    assert not proof['sourceExecuted']
    assert (binding['module'], binding['name'], binding['operation']) == ('env','transfer','uint8-copy-within')
    copy = binding['copy']
    assert raw[copy['offset']:copy['offset']+copy['bytes']].startswith(b'function copy(')
    assert [(s['operation'],s['destination'],s['length']) for s in proof['writeSites']] == [
        ('copyWithin', None, None), ('indexed-write',17,1), ('indexed-write',None,4), ('set',60,2)]
    assert copy_bindings(path, pin, 'other')['bindings'] == []
    with pytest.raises(ValueError, match='identity differs'):
        copy_bindings(path, '0'*64, 'linear')
    changed = raw.replace(b'{ env:imports }', b'{ env:imports, env:other }')
    path.write_bytes(changed)
    assert copy_bindings(path, sha256(changed).hexdigest(), 'linear')['bindings'] == []
