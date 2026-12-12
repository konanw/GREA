"""Bounded, byte-pinned WABT views for selected functions; never execute WASM."""
import argparse
import hashlib
import json
import re
import queue
import subprocess
import time
from pathlib import Path

from grea.host import interactive
from grea.host.provider_tools import executable_or_install
from grea.kernel.io import safe, new_output, write_json
from grea.recovery.code.wasm.wasm_code_sources import _u32, _scan_wasm
from grea.recovery.code.wasm.unity_method_overlay import pinned


def digest(data):
    return hashlib.sha256(data).hexdigest()


def leb(value):
    result = bytearray()
    while True:
        byte, value = value & 127, value >> 7
        result.append(byte | (128 if value else 0))
        if not value:
            return bytes(result)


def analysis_module(raw, selected):
    """Keep exact selected code, types, imports and function indices.

    Unselected bodies become unreachable. Data, custom metadata and start are
    removed. This deliberately is NOT a behavior-preserving executable module.
    """
    if len(raw) > 256 * 1024**2 or not raw.startswith(b'\0asm\x01\0\0\0'):
        raise ValueError('Expected a bounded WASM v1 module')
    if not isinstance(selected, list) or not 1 <= len(selected) <= 128:
        raise ValueError('Select 1..128 pinned function bodies')
    wanted = {}
    for row in selected:
        index = row.get('functionIndex')
        if type(index) is not int or index < 0 or index in wanted or not re.fullmatch('[a-f0-9]{64}', row.get('sha256', '')):
            raise ValueError('Distinct function indices and exact body hashes required')
        wanted[index] = row['sha256']
    bodies, _, _ = _scan_wasm(raw)
    if len(bodies) > 300000:
        raise ValueError('Function count exceeds static inspection budget')
    found = {body['functionIndex']: body for body in bodies if body['functionIndex'] in wanted}
    if set(found) != set(wanted):
        raise ValueError('Selected function has no local body')
    offsets = {}
    for index, body in found.items():
        if body['sha256'] != wanted[index] or body['bytes'] > 1024**2:
            raise ValueError('Selected body identity or size differs')
        offsets[body['offset']] = index
    result = bytearray(raw[:8])
    cursor, seen = 8, set()
    while cursor < len(raw):
        kind = raw[cursor]
        size, start = _u32(raw, cursor + 1, len(raw))
        end = start + size
        if end > len(raw):
            raise ValueError('Truncated source section')
        payload, cursor = raw[start:end], end
        if kind in (0, 8, 11, 12):
            continue
        if kind == 10:
            count, pos = _u32(raw, start, end)
            parts = [leb(count)]
            for _ in range(count):
                length, at = _u32(raw, pos, end)
                pos = at + length
                if pos > end:
                    raise ValueError('Truncated code body')
                if at in offsets:
                    seen.add(offsets[at])
                    code = raw[at:pos]
                else:
                    code = b'\x00\x00\x0b'  # zero locals, unreachable, end
                parts.extend((leb(len(code)), code))
            if pos != end:
                raise ValueError('Trailing code section bytes')
            payload = b''.join(parts)
        result.extend(bytes([kind]) + leb(len(payload)) + payload)
    if seen != set(wanted):
        raise ValueError('Selected body offsets were not retained')
    return bytes(result), found


def run_decompiler(executable, module, additional_args=()):
    proc = interactive.start([executable, *additional_args, str(module)], module.parent)
    buffers = {'events': bytearray(), 'stderr': bytearray()}
    deadline = time.monotonic() + 60
    try:
        with interactive.capture(proc, b'') as chunks:
            streams = 2
            while streams:
                if time.monotonic() >= deadline:
                    raise ValueError('Static decompiler exceeded 60 seconds')
                try:
                    name, block = chunks.get(timeout=.25)
                except queue.Empty:
                    continue
                if block is None:
                    streams -= 1
                elif isinstance(block, OSError):
                    raise block
                else:
                    buffers[name].extend(block)
                    limit = 64 * 1024**2 if name == 'events' else 1024**2
                    if len(buffers[name]) > limit:
                        raise ValueError('Static decompiler output exceeds budget')
            if proc.wait(timeout=max(.1, deadline-time.monotonic())):
                raise ValueError('WABT static decompiler failed: ' + buffers['stderr'][:2048].decode('utf-8', 'replace'))
        return buffers['events'].decode('utf-8')
    finally:
        if proc.poll() is None:
            interactive.signal_owned(proc, 'SIGKILL')
        proc.wait()
        if hasattr(proc, 'close'):
            proc.close()


def select_views(text, wanted):
    views, names, header = {}, {}, []
    active, name = None, None
    for line in text.splitlines(keepends=True):
        match = re.match(r'(?:export |import )?function ([^(]+)', line)
        if match:
            active, header, name = None, [], match[1]
        if active is None:
            header.append(line)
        index = re.search(r'// func(\d+)', line)
        if index and name:
            active = int(index[1])
            if name in names and names[name] != active:
                raise ValueError('Ambiguous WABT function name')
            names[name] = active
            if active in wanted:
                if active in views:
                    raise ValueError('Duplicate static function view')
                views[active] = list(header)
            header = []
        elif active in wanted:
            views[active].append(line)
        if line.rstrip() == '}':
            active, name, header = None, None, []
    if set(views) != set(wanted):
        raise ValueError('Incomplete static decompiler view; original indices must match')
    return {index: ''.join(lines) for index, lines in views.items()}, names


def select_wat(text, wanted):
    """Keep stack-form instructions and hexadecimal float constants verbatim.

    Unlike the C-like view, this representation cannot flatten a-(b+c) into
    a-b+c. Function indices include imports and belong to this module only.
    """
    views, active = {}, None
    for line in text.splitlines(keepends=True):
        match = re.match(r'  \(func \(;(\d+);\)', line)
        if match:
            active = int(match[1])
            if active in wanted:
                if active in views:
                    raise ValueError('Duplicate WAT function index')
                views[active] = [line]
        elif line.startswith('  (') or line.startswith(')'):
            active = None
        elif active in wanted:
            views[active].append(line)
    if set(views) != set(wanted):
        raise ValueError('Incomplete exact WAT instruction view')
    return {index: ''.join(lines) for index, lines in views.items()}


def inspect(args):
    manifest = safe(args.manifest)
    if manifest.stat().st_size > 1024**2:
        raise ValueError('Inspection request exceeds budget')
    spec = json.loads(pinned(manifest, args.expected_manifest))
    if spec.get('schemaVersion') != 1:
        raise ValueError('Expected inspection schemaVersion 1')
    source = safe(manifest.parent/spec['source']['path'])
    if source.stat().st_size > 256*1024**2:
        raise ValueError('Source module exceeds budget')
    raw = pinned(source, spec['source']['sha256'])
    reduced, bodies = analysis_module(raw, spec['functions'])
    forwarders = None
    if "forwarderBindings" in spec:
        from grea.recovery.code.wasm.wasm_forwarders import bound_analysis
        forwarders = bound_analysis(spec["forwarderBindings"], spec["source"]["sha256"],
            {index: raw[body["offset"]:body["offset"]+body["bytes"]] for index,body in bodies.items()})
    executable = executable_or_install('wasm-decompile', 'wabt')
    disassembler = executable_or_install('wasm2wat', 'wabt')
    version = subprocess.run([executable, '--version'], capture_output=True, timeout=5, check=True).stdout.decode().strip()
    wat_version = subprocess.run([disassembler, '--version'], capture_output=True, timeout=5, check=True).stdout.decode().strip()
    out = new_output(args.output, [manifest, source])
    module = out/'selected-static-only.wasm'
    module.write_bytes(reduced)
    views, names = select_views(run_decompiler(executable, module), bodies)
    wat_views = select_wat(run_decompiler(disassembler, module, ('--no-debug-names',)), bodies)
    records = []
    for index, body in bodies.items():
        code = raw[body['offset']:body['offset']+body['bytes']]
        exact = out/f'{index}.body.bin'
        exact.write_bytes(code)
        view = out/f'{index}.dcmp'
        view.write_text('// Source module SHA256: '+spec['source']['sha256']+'; functionIndex: '+str(index)+'\n// Unverified C-like review aid. WABT display rounds float literals and may omit required parentheses, print rotations as shifts, or hide shift signedness. Check paired stack-form WAT and exact body bytes.\n' + views[index], newline="\n")
        wat = out/f'{index}.wat'
        wat.write_text(wat_views[index], newline="\n")
        records.append(dict(moduleSha256=spec['source']['sha256'], functionIndex=index, sha256=body['sha256'], sourceOffset=body['offset'], bytes=body['bytes'], exactBody=exact.name, view=view.name, viewSha256=digest(view.read_bytes()), wat=wat.name, watSha256=digest(wat.read_bytes()), typeSignature=body['typeSignature']))
    if forwarders is not None:
        for record in records:
            record['forwarderCandidate'] = forwarders[record['functionIndex']]
        write_json(out/'forwarder-analysis.json', dict(moduleSha256=spec['source']['sha256'],
            bindings=spec['forwarderBindings'], methods=records,
            recognized=sum(value is not None for value in forwarders.values()),
            manualReview=sum(value is None for value in forwarders.values()),
            automaticSemanticProof=False, projectChanged=False, native='not_run',
            limitations=['Exact bounded instruction shapes under caller-reviewed ABI bindings only.',
                'Resolve helper semantics, interface slot/type, parameter and fallback metadata before generating C#.',
                'Null result means manual review, never an empty recovered body; Unity validation remains required.']))
    write_json(out/'function-names.json', names)
    write_json(out/'function-identities.json', {name:dict(moduleSha256=spec['source']['sha256'],functionIndex=index) for name,index in names.items()})
    report = dict(schemaVersion=1, source=dict(path=str(source),sha256=spec['source']['sha256']), request=dict(path=str(manifest),sha256=args.expected_manifest), decompiler=dict(path=executable,version=version,sha256=digest(Path(executable).read_bytes())), disassembler=dict(path=disassembler,version=wat_version,sha256=digest(Path(disassembler).read_bytes())), analysisModuleSha256=digest(reduced), functions=records, sourceExecuted=False, native='not_run', limitations=['Analysis module is not behavior equivalent: unselected bodies are unreachable; data/custom/start sections removed. Never run it.', 'Function names and indices are module-local: retain moduleSha256 with every lookup; cross-module index matches are not identities.', 'Function indices, types, imports and selected body bytes are retained; use original module for data and indirect-call evidence.', 'WABT C-like text is an unverified aid, not recovered C# or proof of semantics. Float literals may be rounded, required parentheses omitted, rotations printed as shifts and shift signedness hidden. Verify arithmetic grouping, integer operations and constants against paired stack-form WAT and exact bytes.', 'No inferred source method names, generic types, field layouts or automatic adoption.'])
    if getattr(args, 'csharp_view', False):
        from grea.recovery.code.wasm.wasm_csharp_views import convert
        csharp, tool = convert(raw, bodies, out)
        for record in records:
            record['wasmCSharp'] = csharp[record['functionIndex']]
        report['wasm2usharp'] = tool
    write_json(out/'wasm-inspection.json', report)
    return dict(status='inspected', functions=len(records), report=str(out/'wasm-inspection.json'), sourceExecuted=False, projectChanged=False, native='not_run')
