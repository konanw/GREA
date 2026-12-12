import hashlib
import json
import shutil
import struct
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from grea.recovery.code.wasm.method_fragments import prepare
from recovery.test_wasm_code_sources import section, uleb


# Underlying kind, C# spelling, WASM load and store, natural alignment, call argument narrowing.
CASES = [
    (4, 'sbyte', 0x2c, 0x3a, 0, 'c0'), (5, 'byte', 0x2d, 0x3a, 0, '41ff0171'),
    (6, 'short', 0x2e, 0x3b, 1, 'c1'), (7, 'ushort', 0x2f, 0x3b, 1, '41ffff0371'),
    (8, 'int', 0x28, 0x36, 2, ''), (9, 'uint', 0x28, 0x36, 2, ''),
    (10, 'long', 0x29, 0x37, 3, ''), (11, 'ulong', 0x29, 0x37, 3, ''),
]


def recover(root, case, *, backing_flags=0, invalid_lane=False, wrong_load=False, payload_name='value__'):
    kind, spelling, load, store, align, narrow = case
    wide = kind in (10, 11)
    lane = 0x7e if wide else 0x7f
    number = 'long' if wide else 'int'
    namespace = 'E' + str(kind)
    root.mkdir(exist_ok=True)
    strings = bytearray()

    def name(text):
        index = len(strings)
        strings.extend(text.encode() + b'\0')
        return index

    owners = [('Host', namespace, 1, 0, 1, 0, 4), ('Object', 'System', -1, 0, 0, 4, 0),
              ('Mode', namespace, 3, 1, 1, 4, 0), ('Enum', 'System', 1, 0, 0, 4, 0)]
    types = b''.join(struct.pack('<IIiiiiiIiiiiiiiiHHHHHHHHII', name(n), name(ns), i, -1, parent, -1, -1, 1,
                                 fs, ms, 0, 0, 0, -1, 0, 0, mc, 0, fc, 0, 0, 0, 0, 0, int(i == 2), 0x02000001+i)
                     for i, (n, ns, parent, fs, fc, ms, mc) in enumerate(owners))
    signatures = [('Round', 6, 0, 1, 6), ('Echo', 2, 1, 1, 0x11), ('Store', 4, 2, 1, 6), ('Read', 6, -1, 0, 6)]
    methods = b''.join(struct.pack('<IiiiiIHHHH', name(n), 0, ret, start, -1, 0x06000001+i, flags, 0, 65535, count)
                       for i, (n, ret, start, count, flags) in enumerate(signatures))
    params = b''.join(struct.pack('<IIi', name(n), 0x08000001+i, ti) for i, (n, ti) in enumerate([('bits', 6), ('v', 2), ('bits', 6)]))
    fields = struct.pack('<IiI', name('Current'), 2, 0x04000001) + struct.pack('<IiI', name(payload_name), 5, 0x04000002)
    raw = bytearray(8 + 31*8)
    struct.pack_into('<II', raw, 0, 0xfab11baf, 29)
    for table, data in [(2, strings), (5, methods), (10, params), (11, fields), (19, types)]:
        struct.pack_into('<II', raw, 8 + table*8, len(raw), len(data))
        raw.extend(data)
    memory = bytearray(512)
    for i, k in enumerate([18, 28, 17, 18, 1, kind, 10 if wide else 8]):
        struct.pack_into('<I', memory, 128 + i*4, 256 + i*8)
        struct.pack_into('<II', memory, 256 + i*8, i if i < 4 else 0, k << 16 | 6 | (backing_flags if i == 5 else 0))
    struct.pack_into('<II', memory, 32+24, 7, 128)
    struct.pack_into('<II', memory, 32+40, 4, 192)
    struct.pack_into('<IIII', memory, 192, 400, 0, 404, 0)
    struct.pack_into('<II', memory, 400, 8, 0)
    arg_lane = (0x7f if wide else 0x7e) if invalid_lane else lane
    wasm_types = [(bytes([0x7f, lane, 0x7f]), bytes([lane])), (bytes([arg_lane, 0x7f]), bytes([lane])),
                  (bytes([0x7f, lane, 0x7f]), b''), (bytes([0x7f, 0x7f]), bytes([lane]))]
    bodies = [bytes.fromhex('002001' + narrow + '410010010b'), bytes.fromhex('0020000b'),
              bytes.fromhex('0020002001') + bytes([store, align, 8, 0x0b]),
              bytes.fromhex('002000') + bytes([0x28 if wrong_load else load, 2 if wrong_load else align, 8, 0x0b])]
    wasm = (b'\0asm\1\0\0\0' + section(1, b'\4' + b''.join(b'\x60' + uleb(len(a)) + a + uleb(len(r)) + r for a, r in wasm_types))
            + section(3, bytes([4, 0, 1, 2, 3])) + section(4, b'\1\x70\0\4') + section(5, b'\1\0\1')
            + section(9, bytes.fromhex('010041000b0400010203')) + section(10, b'\4' + b''.join(uleb(len(b)) + b for b in bodies))
            + section(11, b'\1\0\x41\0\x0b' + uleb(len(memory)) + memory))
    dump = f'''// Image 0: Game.dll - 0
// Namespace: {namespace}
public class Host // TypeDefIndex: 0
{{
public Mode Current; // 0x8
// RVA: 0x0
public {number} Round({number} bits) {{ }}
// RVA: 0x1
private static Mode Echo(Mode v) {{ }}
// RVA: 0x2
public void Store({number} bits) {{ }}
// RVA: 0x3
public {number} Read() {{ }}
}}
// Namespace: System
public class Object // TypeDefIndex: 1
{{
}}
// Namespace: {namespace}
public enum Mode // TypeDefIndex: 2
{{
public {spelling} {payload_name}; // 0x0
}}
// Namespace: System
public class Enum // TypeDefIndex: 3
{{
}}
'''

    def pin(filename, data):
        path = root / filename
        path.write_bytes(data)
        return dict(path=str(path), sha256=hashlib.sha256(data).hexdigest())

    request = dict(schemaVersion=1, profile='instance-state-v1', metadata=pin('metadata', raw), dump=pin('dump', dump.encode()),
                   segments=[pin('module', wasm)], metadataRegistrationAddress=32, methods=[0, 1, 2, 3])
    spec = pin('request.json', json.dumps(request).encode())
    args = SimpleNamespace(manifest=spec['path'], expected_manifest=spec['sha256'], output=str(root/'out'))
    return json.loads(Path(prepare(args)['report']).read_bytes())


@pytest.mark.parametrize('case', CASES, ids=[case[1] for case in CASES])
def test_enum_call_return_and_addressable_field_use_registered_storage(tmp_path, case):
    report = recover(tmp_path, case)
    assert not report['blockedMethods'], report['blockedMethods']
    call, = (op for op in report['methods'][0]['stateIR']['operations'] if op['kind'] == 'call')
    proof, = call['source']['enumParameters']
    assert proof == dict(parameter=0, underlying=case[1], wasmType=0x7e if case[0] >= 10 else 0x7f,
                         underlyingKind=case[0], typeDefinitionIndex=2, parentDefinitionIndex=3,
                         metadataFieldIndex=1, registeredFieldTypeIndex=5)
    assert call['source']['enumResult'] == {k: v for k, v in proof.items() if k != 'parameter'}
    for method in report['methods'][2:]:
        field, = method['fieldBindings']
        assert field['identity'] == '17:2' and field['enumUnderlying'] == case[1]


@pytest.mark.parametrize('flags', [0x10, 1 << 29, 1 << 30])
def test_static_byref_and_pinned_backings_do_not_prove_an_enum(tmp_path, flags):
    report = recover(tmp_path, CASES[1], backing_flags=flags)
    assert not report['methods']


def test_missing_payload_wrong_wasm_lane_and_wrong_field_width_remain_blocked(tmp_path):
    assert not recover(tmp_path/'name', CASES[1], payload_name='other')['methods']
    assert not recover(tmp_path/'float', (12, 'float', 0x2a, 0x38, 2, ''))['methods']
    for case in (CASES[1], CASES[-1]):
        report = recover(tmp_path/case[1], case, invalid_lane=True)
        assert {0, 1} <= {m['metadataMethodIndex'] for m in report['blockedMethods']}
    report = recover(tmp_path/'width', CASES[1], wrong_load=True)
    assert {m['metadataMethodIndex'] for m in report['blockedMethods']} == {3}


def test_regenerated_calls_and_stores_preserve_signed_and_unnamed_values(tmp_path):
    dotnet = shutil.which('dotnet')
    if not dotnet or not any(s.startswith('8.') for s in subprocess.check_output([dotnet, '--list-sdks'], text=True).splitlines()):
        pytest.skip('.NET 8 SDK unavailable')
    classes, checks = [], []
    for case in CASES:
        kind, spelling = case[:2]
        number = 'long' if kind >= 10 else 'int'
        report = recover(tmp_path/spelling, case)
        assert not report['blockedMethods']
        members = [m['signature'].rsplit('{', 1)[0] + '{\n' + m['source'] + '\n}' for m in report['methods']]
        classes.append(f'namespace E{kind} {{ public enum Mode : {spelling} {{ Zero }} public class Host {{ public Mode Current; '
                       + '\n'.join(members) + ' } }')
        checks.append(f'''{{ var host = new E{kind}.Host(); foreach ({number} bits in new {number}[] {{ 0, -1, 128, 255, 0x8001, {number}.MinValue, {number}.MaxValue }}) {{
            {number} expected = unchecked(({number})({spelling})bits); host.Store(bits);
            if (host.Read() != expected || host.Round(bits) != expected) throw new System.Exception("{spelling}: " + bits); }} }}''')
    (tmp_path/'Probe.cs').write_text('\n'.join(classes) + '\nclass Probe { static void Main() {\n' + '\n'.join(checks) + '\n}}')
    project = tmp_path/'Probe.csproj'
    project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                       '<OutputType>Exe</OutputType><EnableDefaultCompileItems>false</EnableDefaultCompileItems></PropertyGroup>'
                       '<ItemGroup><Compile Include="Probe.cs" /></ItemGroup></Project>')
    subprocess.run([dotnet, 'run', '--project', str(project), '-p:NuGetAudit=false'], cwd=tmp_path, check=True, timeout=60)
