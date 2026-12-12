"""Source-pinned binary record tables to editable JSON; no inferred field layouts."""
import argparse
import hashlib
import json
import math
import re
import struct
from pathlib import Path

from grea.kernel.io import safe, new_output, write_json
from grea.recovery.layout import LayoutPlanner

FORMATS = {'uint8':'B','int8':'b','uint16':'H','int16':'h','uint32':'I','int32':'i',
           'uint64':'Q','int64':'q','fixed32':'q','float32':'f','float64':'d'}


def validate_schema(schema, depth=0):
    if depth > 16:
        raise ValueError('Nested record depth exceeds 16')
    if schema.get('byteOrder') not in ('big', 'little'):
        raise ValueError('Explicit byteOrder required')
    fields = schema['fields']
    if not 1 <= len(fields) <= 256:
        raise ValueError('Expected 1..256 fields')
    names = set()
    for field in fields:
        name = field['name']
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,127}', name) or name in names:
            raise ValueError('Invalid or duplicate field name')
        names.add(name)
        if field['type'] not in (*FORMATS, 'string32z', 'record'):
            raise ValueError('Unsupported wire field type')
        if field['type'] == 'record':
            validate_schema(dict(byteOrder=schema['byteOrder'],fields=field['fields'],evidence=schema.get('evidence')),depth+1)
        if 'count' in field and (type(field['count']) is not int or not 0 <= field['count'] <= 4096):
            raise ValueError('Explicit bounded fixed array length required')
    if not schema.get('evidence'):
        raise ValueError('Field layout requires pinned source evidence')


def decode_table(raw, schema):
    validate_schema(schema)
    endian = '>' if schema['byteOrder'] == 'big' else '<'
    if len(raw) < 20:
        raise ValueError('Truncated table header')
    magic, size, version, count, opaque = struct.unpack_from(endian+'5I', raw)
    if magic != schema['magic'] or size != len(raw) or version != schema['version'] or count > 1_000_000:
        raise ValueError('Table header identity, size, version or count differs')
    cursor = 20
    rows = []
    def scalar(field):
        nonlocal cursor
        typ = field['type']
        if typ == 'record':
            return {f['name']: [scalar(f) for _ in range(f['count'])] if 'count' in f else scalar(f) for f in field['fields']}
        if typ == 'string32z':
            if cursor + 4 > len(raw):
                raise ValueError('Truncated string length')
            length = struct.unpack_from(endian+'I',raw,cursor)[0]
            cursor += 4
            if not 1 <= length <= field.get('maxBytes', 1048576) or cursor+length > len(raw):
                raise ValueError('Invalid bounded string length')
            value = raw[cursor:cursor+length]
            cursor += length
            if value[-1:] != b'\0' or b'\0' in value[:-1]:
                raise ValueError('Invalid terminated string')
            return value[:-1].decode('utf-8')
        fmt = endian + FORMATS[typ]
        width = struct.calcsize(fmt)
        if cursor+width > len(raw):
            raise ValueError('Truncated record')
        value = struct.unpack_from(fmt,raw,cursor)[0]
        cursor += width
        if typ.startswith('float') and not math.isfinite(value):
            raise ValueError('Nonfinite floats need an explicit representation')
        if typ == 'fixed32':
            return {'rawValue': str(value)}
        if typ in ('int64','uint64'):
            return str(value)
        return value
    for _ in range(count):
        row = {}
        for field in schema['fields']:
            row[field['name']] = [scalar(field) for _ in range(field['count'])] if 'count' in field else scalar(field)
        rows.append(row)
    if cursor != len(raw):
        raise ValueError('Unconsumed bytes: field layout is incomplete')
    return {'schemaVersion':1,'rows':rows}, {'magic':magic,'size':size,'version':version,'count':count,'opaque':opaque}


def encode_table(document, schema, header):
    endian = '>' if schema['byteOrder'] == 'big' else '<'
    data = bytearray()
    def scalar(value, field):
        typ = field['type']
        if typ == 'record':
            result = bytearray()
            for child in field['fields']:
                child_value = value[child['name']]
                if 'count' in child:
                    if len(child_value) != child['count']:
                        raise ValueError('Nested fixed array length changed')
                    for item in child_value:
                        result.extend(scalar(item, child))
                else:
                    result.extend(scalar(child_value, child))
            return bytes(result)
        if typ == 'string32z':
            raw = value.encode('utf-8') + b'\0'
            return struct.pack(endian+'I',len(raw)) + raw
        if typ == 'fixed32':
            value = int(value['rawValue'])
        elif typ in ('int64','uint64'):
            value = int(value)
        return struct.pack(endian+FORMATS[typ],value)
    for row in document['rows']:
        for field in schema['fields']:
            value = row[field['name']]
            if 'count' in field:
                if len(value) != field['count']:
                    raise ValueError('Fixed array length changed')
                for item in value:
                    data.extend(scalar(item,field))
            else:
                data.extend(scalar(value,field))
    return struct.pack(endian+'5I',header['magic'],20+len(data),header['version'],len(document['rows']),header['opaque'])+data


def export(args):
    plan = safe(args.plan)
    if plan.stat().st_size > 64*1024**2:
        raise ValueError('Table plan exceeds 64 MiB')
    raw = plan.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.expected_plan:
        raise ValueError('Table plan changed')
    spec = json.loads(raw)
    if spec.get('schemaVersion') != 1 or not 1 <= len(spec['tables']) <= 50000:
        raise ValueError('Expected bounded table plan v1')
    pins = [plan]
    for schema in spec['schemas'].values():
        validate_schema(schema)
        for evidence in schema['evidence']:
            p = safe(plan.parent / evidence['path'])
            if hashlib.sha256(p.read_bytes()).hexdigest() != evidence['sha256']:
                raise ValueError('Field evidence changed')
            pins.append(p)
    total = 0
    sources = []
    identities = set()
    for row in spec['tables']:
        if row['identity'] in identities or row['schema'] not in spec['schemas']:
            raise ValueError('Duplicate identity or missing schema')
        identities.add(row['identity'])
        p = safe(plan.parent / row['path'])
        if p.stat().st_size > 128*1024**2:
            raise ValueError('Table exceeds 128 MiB')
        raw = p.read_bytes(); total += len(raw)
        if total > 2*1024**3 or hashlib.sha256(raw).hexdigest() != row['sha256']:
            raise ValueError('Table changed or source budget exceeded')
        sources.append((row,p));pins.append(p)
    out = new_output(args.output,pins)
    planner = LayoutPlanner('unity')
    records,failures = [],[]
    for row,p in sources:
        try:
            raw = p.read_bytes()
            if hashlib.sha256(raw).hexdigest() != row['sha256']:
                raise ValueError('Table changed during export')
            schema = spec['schemas'][row['schema']]
            document,header = decode_table(raw,schema)
            # Reload the actual JSON representation before checking the inverse.
            serialized = json.dumps(document,ensure_ascii=False,allow_nan=False,indent=2)+'\n'
            if encode_table(json.loads(serialized),schema,header) != raw:
                raise ValueError('JSON roundtrip is not byte-exact')
            target = planner.path(row['identity'],'config','.json',metadata={'logicalPath':row['logicalPath'],'sourceName':row['name']})
            dest = out/target;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_text(serialized,encoding='utf-8', newline="\n")
            records.append(dict(identity=row['identity'],schema=row['schema'],name=row['name'],sourceSha256=row['sha256'],
                target=target,sha256=hashlib.sha256(dest.read_bytes()).hexdigest(),rows=len(document['rows']),
                header=header,byteExactRoundtrip=True,runtimeKey=row.get('runtimeKey'),addresses=row.get('addresses',[])))
            if row.get('originalPayloadSha256'):
                records[-1]['originalPayloadSha256'] = row['originalPayloadSha256']
                records[-1]['decodeEvidence'] = row.get('decodeEvidence')
        except (ValueError,UnicodeError,struct.error) as error:
            failures.append(dict(identity=row['identity'],name=row['name'],reason=str(error)))
    report=dict(schemaVersion=1,status='partial' if failures else 'exported',sourcePlanSha256=args.expected_plan,
        records=records,failures=failures,schemas=spec['schemas'],runtime='not_verified',native='not_run')
    write_json(out/'table-export.json',report)
    return dict(status=report['status'],report=str(out/'table-export.json'),tables=len(records),
        rows=sum(r['rows'] for r in records),failures=len(failures),native='not_run')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for flag in ('plan','expected-plan','output'):
        parser.add_argument('--'+flag,required=True)
    return Command('config','decode-binary-tables',(),parser,{'command':'config','action':'decode-binary-tables'},
        'Decode source-evidenced record layouts to editable JSON with byte-exact inverse checks.',
        structured(lambda a:development_result(a,operation=export)))
