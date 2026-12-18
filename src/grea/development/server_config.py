"""Game configuration bundles (protobuf schema + JSON data) and the spreadsheet editing loop.

build:  protoc turns the schema into a descriptor set (and, on request, C# types for Unity), then the
        framework's grea-config checks the JSON tables and writes server.bundle, client.bundle and
        manifest.json (versions are the bundles' SHA-256).
excel:  JSON tables <-> one .xlsx workbook, one sheet per table. Row 1 holds field names, row 2 the
        value kind (string, number, bool, json); JSON stays the single source, the workbook is an editor.
        Only the Python standard library is used, so no spreadsheet package is required.
"""
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from grea.host.provider_tools import executable_or_install, go_environment

from .server_framework import framework_root

NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def _protoc_include(protoc):
    return str(Path(protoc).resolve().parent.parent / 'include')


def build(schema, root, data, output, csharp_out=None):
    schema, data, output = Path(schema).resolve(), Path(data).resolve(), Path(output).resolve()
    protos = sorted(p.relative_to(schema).as_posix() for p in schema.rglob('*.proto'))
    if not protos:
        raise ValueError('No .proto files under --schema')
    protoc = executable_or_install('protoc')
    fw = framework_root()
    with tempfile.TemporaryDirectory(prefix='grea-config-') as td:
        descriptors = Path(td) / 'set.pb'
        args = [protoc, '-I', str(schema), '-I', str(fw / 'api'), '-I', _protoc_include(protoc), '--include_imports',
                f'--descriptor_set_out={descriptors}']
        if csharp_out:
            Path(csharp_out).mkdir(parents=True, exist_ok=True)
            args.append(f'--csharp_out={Path(csharp_out).resolve()}')
        r = subprocess.run([*args, *protos], capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise ValueError('protoc failed: ' + r.stderr.strip()[-2000:])
        go = executable_or_install('go')
        env = go_environment(GOFLAGS='-mod=readonly', GOPROXY='off', GOTOOLCHAIN='local', GOWORK='off')
        r = subprocess.run([go, 'run', './cmd/grea-config', 'build', '-descriptors', str(descriptors), '-root', root,
                            '-data', str(data), '-out', str(output)], cwd=fw, env=env, capture_output=True, text=True, timeout=600)
    if r.returncode:
        return dict(status='failed', report=r.stderr.strip()[-6000:])
    return dict(status='ok', output=str(output), manifest=json.loads(r.stdout), csharp=str(csharp_out) if csharp_out else None)


# ---------- spreadsheet ----------

def _kind(values):
    kinds = set()
    for v in values:
        if v is None:
            continue
        kinds.add('bool' if isinstance(v, bool) else 'number' if isinstance(v, (int, float)) else
                  'string' if isinstance(v, str) else 'json')
    if not kinds:
        return 'string'
    return kinds.pop() if len(kinds) == 1 else 'json'


def _col(n):
    s = ''
    while True:
        n, r = divmod(n, 26)
        s = chr(65 + r) + s
        if n == 0:
            return s
        n -= 1


def _cell(ref, value):
    if isinstance(value, bool):
        return f'<c r="{ref}" t="b"><v>{int(value)}</v></c>'
    if isinstance(value, (int, float)):
        return f'<c r="{ref}"><v>{value}</v></c>'
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>'


def excel_export(data, workbook):
    """Write every <table>.json array of data into one sheet of workbook."""
    data, workbook = Path(data), Path(workbook)
    tables = sorted(p for p in data.glob('*.json'))
    if not tables:
        raise ValueError('No <table>.json files in --data')
    sheets = []
    for path in tables:
        rows = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError(f'{path.name} must be a JSON array of objects')
        fields = []
        for r in rows:
            fields += [k for k in r if k not in fields]
        kinds = [_kind([r.get(f) for r in rows]) for f in fields]
        lines = [[*fields], kinds]
        for r in rows:
            line = []
            for f, k in zip(fields, kinds):
                v = r.get(f)
                line.append(None if v is None else json.dumps(v, ensure_ascii=False) if k == 'json' else v)
            lines.append(line)
        xml = ''.join('<row r="%d">%s</row>' % (i + 1, ''.join(_cell(f'{_col(j)}{i + 1}', v) for j, v in enumerate(line) if v is not None))
                      for i, line in enumerate(lines))
        sheets.append((path.stem, '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="%s"><sheetData>%s</sheetData></worksheet>' % (NS['m'], xml)))
    names = [n for n, _ in sheets]
    if any(len(n) > 31 or re.search(r'[\[\]:*?/\\]', n) for n in names):
        raise ValueError('Table names must be valid sheet names (at most 31 characters, no []:*?/\\)')
    workbook.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(workbook, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   + ''.join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(len(sheets)))
                   + '</Types>')
        z.writestr('_rels/.rels', '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/workbook.xml', '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="%s" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>%s</sheets></workbook>'
                   % (NS['m'], ''.join(f'<sheet name="{escape(n)}" sheetId="{i + 1}" r:id="r{i + 1}"/>' for i, n in enumerate(names))))
        z.writestr('xl/_rels/workbook.xml.rels', '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + ''.join(f'<Relationship Id="r{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>' for i in range(len(sheets)))
                   + '</Relationships>')
        for i, (_, xml) in enumerate(sheets):
            z.writestr(f'xl/worksheets/sheet{i + 1}.xml', xml)
    return dict(status='ok', workbook=str(workbook), tables=names)


def _ref_col(ref):
    letters = re.match(r'[A-Z]+', ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def excel_import(workbook, data):
    """Turn each sheet back into <sheet>.json (sheets edited in a spreadsheet program are supported)."""
    workbook, data = Path(workbook), Path(data)
    with zipfile.ZipFile(workbook) as z:
        shared = []
        if 'xl/sharedStrings.xml' in z.namelist():
            for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('m:si', NS):
                shared.append(''.join(t.text or '' for t in si.iter('{%s}t' % NS['m'])))
        wb = ET.fromstring(z.read('xl/workbook.xml'))
        rels = ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))
        targets = {r.get('Id'): r.get('Target') for r in rels}
        rid = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
        written = []
        for sheet in wb.find('m:sheets', NS):
            name = sheet.get('name')
            target = targets[sheet.get(rid)].lstrip('/')
            target = target if target.startswith('xl/') else 'xl/' + target
            rows = []
            for row in ET.fromstring(z.read(target)).find('m:sheetData', NS):
                values = {}
                for c in row:
                    t, v = c.get('t'), c.find('m:v', NS)
                    if t == 'inlineStr':
                        val = ''.join(x.text or '' for x in c.iter('{%s}t' % NS['m']))
                    elif v is None:
                        continue
                    elif t == 's':
                        val = shared[int(v.text)]
                    elif t == 'b':
                        val = v.text == '1'
                    elif t == 'str':
                        val = v.text or ''
                    else:
                        num = float(v.text)
                        val = int(num) if num.is_integer() else num
                    values[_ref_col(c.get('r'))] = val
                rows.append(values)
            if len(rows) < 2:
                raise ValueError(f'sheet {name}: needs the field row and the kind row')
            fields, kinds = rows[0], rows[1]
            out = []
            for n, r in enumerate(rows[2:], start=3):
                if not r:
                    continue
                obj = {}
                for col, value in r.items():
                    if col not in fields:
                        raise ValueError(f'sheet {name} row {n}: value in a column without a field name')
                    kind = kinds.get(col, 'string')
                    if kind == 'json':
                        try:
                            value = json.loads(value)
                        except (TypeError, ValueError):
                            raise ValueError(f'sheet {name} row {n}: column {fields[col]} must hold JSON')
                    elif kind == 'string':
                        value = str(value)
                    obj[fields[col]] = value
                out.append(obj)
            data.mkdir(parents=True, exist_ok=True)
            (data / f'{name}.json').write_text(json.dumps(out, ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline="\n")
            written.append(name)
    return dict(status='ok', data=str(data), tables=written)


# ---------- Unity client package ----------

def unity_client(project):
    """Install the GREA server client into a Unity project: the package as an embedded package and its
    two runtime libraries (resolved from the locked NuGet sources) under Assets/Plugins/GreaServerClient.
    A library the project already contains under another path is not added twice."""
    from grea.common import package_root
    from grea.host.provider_tools import resolve
    project = Path(project).resolve()
    if not (project / 'Assets').is_dir() or not (project / 'Packages').is_dir():
        raise ValueError('Expected a Unity project with Assets and Packages')
    source = package_root() / 'tools' / 'unity' / 'server-client' / 'com.grea.server-client'
    target = project / 'Packages' / 'com.grea.server-client'
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns('*.meta') if not any(source.rglob('*.meta')) else None)
    plugins = project / 'Assets' / 'Plugins' / 'GreaServerClient'
    plugins.mkdir(parents=True, exist_ok=True)
    installed, skipped = [], []
    for tool, name in (('google-protobuf-csharp', 'Google.Protobuf.dll'),
                       ('system-runtime-compilerservices-unsafe', 'System.Runtime.CompilerServices.Unsafe.dll')):
        elsewhere = [p for p in list((project / 'Assets').rglob(name)) + list((project / 'Packages').rglob(name))
                     if p.parent != plugins and 'com.grea.server-client' not in p.parts]
        if elsewhere:
            skipped.append(dict(library=name, existing=str(elsewhere[0].relative_to(project))))
            continue
        shutil.copy2(resolve(tool), plugins / name)
        installed.append(name)
    return dict(status='ok', package=str(target), plugins=str(plugins), installed=installed, alreadyPresent=skipped,
                next='Open the project in Unity; the package compiles against Google.Protobuf from Assets/Plugins.')
