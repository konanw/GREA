"""Read stripped v22/WebGL component bodies from pinned IL2CPP declarations."""
from collections import Counter
import hashlib
import json
import struct

from grea.recovery.code.wasm.il2cpp_serialization import ALIGN, SerializedFields
from grea.recovery.unity.unity_events import referenced_object
from grea.recovery.unity.unity_semantics import array_data, validate_component


FORMATS = {'bool': 'B', 'char': 'B', 'UInt8': 'B', 'SInt8': 'b', 'SInt16': 'h', 'short': 'h',
           'UInt16': 'H', 'unsigned short': 'H', 'int': 'i', 'SInt32': 'i', 'unsigned int': 'I',
           'UInt32': 'I', 'SInt64': 'q', 'UInt64': 'Q', 'float': 'f', 'double': 'd'}


def wire_values(shape, raw, endian, limit):
    """Bound lengths before allocation and retain exact source spans for top-level fields."""
    at = visited = 0
    ranges = []

    def number(fmt):
        nonlocal at
        value, = struct.unpack_from(endian + fmt, raw, at)
        at += struct.calcsize(endian + fmt)
        return value

    def field(node, depth):
        nonlocal at, visited
        visited += 1
        if visited > limit or depth > 64:
            raise ValueError('Field value or nesting budget exceeded')
        start = at
        typ = node['type']
        aligned = (node.get('metaFlag') or 0) & ALIGN
        if typ == 'string':
            if array_data(node)['type'] != 'char':
                raise ValueError('Invalid scalar string layout')
            length = number('i')
            if not 0 <= length <= len(raw)-at:
                raise ValueError('String extends beyond the original object')
            value = raw[at:at+length].decode('utf-8')
            at += length
            aligned = True
        elif typ in FORMATS:
            value = number(FORMATS[typ])
            if typ == 'bool':
                if value not in (0, 1):
                    raise ValueError('Noncanonical serialized boolean')
                value = bool(value)
        elif len(node['children']) == 1 and node['children'][0]['type'] == 'Array':
            element = array_data(node)
            length = number('i')
            if not 0 <= length <= limit-visited:
                raise ValueError('Array exceeds the remaining value budget')
            value = [field(element, depth+1) for _ in range(length)]
            aligned |= node['children'][0]['metaFlag'] & ALIGN
        elif node['children']:
            value = {}
            for child in node['children']:
                if child['name'] in value:
                    raise ValueError('Duplicate serialized field '+child['name'])
                value[child['name']] = field(child, depth+1)
        else:
            raise ValueError('Unsupported empty wire type '+typ)
        if aligned:
            at = (at + 3) & ~3
            if at > len(raw):
                raise ValueError('Alignment extends beyond the original object')
        if depth == 1:
            ranges.append(dict(field=node['name'], offset=start, bytes=at-start))
        return value

    values = field(shape, 0)
    if at != len(raw):
        raise ValueError(f'Layout consumed {at} of {len(raw)} original bytes')
    return values, ranges


def type_tree(shape):
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode

    def flatten(node, depth):
        yield TypeTreeNode(depth, node['type'], node['name'], node.get('byteSize', -1),
                           node.get('version', 1), m_MetaFlag=node.get('metaFlag', 0))
        for child in node['children']:
            yield from flatten(child, depth+1)
    return TypeTreeNode.from_list(list(flatten(shape, 0)))


class LayoutReadError(ValueError):
    def __init__(self, stage, message):
        super().__init__(message)
        self.stage = stage


def read_verified_layout(obj, shape, tree, limit):
    from UnityPy.helpers import TypeTreeHelper
    from UnityPy.streams import EndianBinaryReader, EndianBinaryWriter

    stage = 'wire-layout'
    try:
        raw = obj.get_raw_data()
        wire, ranges = wire_values(shape, raw, obj.reader.endian, limit)
        reader = EndianBinaryReader(raw, endian=obj.reader.endian)
        data = TypeTreeHelper.read_typetree(tree, reader, assetsfile=obj.assets_file, byte_size=len(raw), check_read=True)
        if data != wire:
            raise ValueError('Field values differ between bounded cursor and UnityPy')
        stage = 'native-prefix'
        head = obj.parse_monobehaviour_head()
        pointers = {name: dict(m_FileID=getattr(head, name).m_FileID, m_PathID=getattr(head, name).m_PathID)
                    for name in ('m_Script', 'm_GameObject')}
        validate_component(shape, data, pointers)
        if data['m_Name'] != head.m_Name or data['m_Enabled'] != head.m_Enabled:
            raise ValueError('Native component name or enabled flag differs')
        stage = 'byte-roundtrip'
        writer = EndianBinaryWriter(endian=obj.reader.endian)
        TypeTreeHelper.write_typetree(data, tree, writer, obj.assets_file)
        if writer.bytes != raw:
            raise ValueError('Encoded fields differ from original object bytes')
        return data, ranges
    except Exception as error:
        raise LayoutReadError(stage, str(error)) from error


def script_identity(document, objects, row):
    original = row.get('requiredSchemaIdentity')
    script = referenced_object(document, objects, row, row['nativePrefix']['fields']['m_Script'])
    if not original or not script or script['type'] != 'MonoScript' or script['status'] != 'parsed':
        raise ValueError('Original MonoScript or stripped serialized type identity unavailable')
    info = script['data']
    layout_hash = info.get('m_PropertiesHash')
    keys = [f'bytes[{i}]' for i in range(16)]
    if not isinstance(layout_hash, dict) or set(layout_hash) != set(keys) or any(type(layout_hash[k]) is not int for k in keys):
        raise ValueError('Original MonoScript has no complete properties hash')
    if bytes(layout_hash[k] for k in keys).hex() != original[3]:
        raise ValueError('MonoScript properties hash differs from the stripped type layout hash')
    if not all(isinstance(info.get(k), str) for k in ('m_Namespace', 'm_ClassName', 'm_AssemblyName')):
        raise ValueError('Missing original MonoScript assembly or class identity')
    return script


def recover(document, assets, job, resource_hash, schema_node, portable):
    from UnityPy.helpers.Tpk import get_typetree_node

    spec = job['il2cppLayouts']
    if resource_hash not in spec['resourceSha256']:
        document['summary']['il2cppLayoutScope'] = 'resource-not-pinned'
        return
    rows = [row for row in document['objects'] if row.get('error', {}).get('code') == 'MISSING_EXACT_MONOBEHAVIOUR_SCHEMA']
    document['summary'].update(il2cppLayoutScope='resource-pinned', il2cppLayoutParsed=0, il2cppLayoutUnparsed=len(rows))
    if not rows:
        return
    try:
        declarations = SerializedFields(spec)
    except (ValueError, KeyError, IndexError, struct.error) as error:
        for row in rows:
            row['layoutFailure'] = dict(stage='metadata-registration', detail=str(error)[:250])
        document['summary']['il2cppLayoutFailureStages'] = {'metadata-registration': len(rows)}
        return
    objects = {(r['file'], r['pathId']): r for r in document['objects']}
    if len(objects) != len(document['objects']):
        raise ValueError('Ambiguous serialized object identity')
    limits = document['parseLimits']
    shapes, evidence, cache, failures = {}, {}, {}, Counter()
    for row in rows:
        stage = 'source-format'
        try:
            asset = assets[int(row['file'])]
            obj = asset.objects[int(row['pathId'])]
            if asset.header.version != 22 or not asset.unity_version.startswith('2021.3.') or int(asset.target_platform) != 20:
                raise ValueError('Managed layout reader requires Unity 2021.3 WebGL serialized file v22')
            stage = 'script-identity'
            script = script_identity(document, objects, row)
            identity = tuple(row['requiredSchemaIdentity'])
            key = (identity, script['file'], script['pathId'])
            stage = 'managed-declarations'
            if key not in cache:
                fields, proof = declarations.shape(script['data'])
                shape = schema_node(get_typetree_node(obj.class_id, obj.version))
                shape['children'].extend(fields)
                shape_id = hashlib.sha256(json.dumps(shape, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                cache[key] = shape, shape_id, type_tree(shape), proof
            shape, shape_id, tree, proof = cache[key]
            budget = min(limits['objectValues'], limits['containerValues']-document['parseUsage']['inlineValues'])
            data, ranges = read_verified_layout(obj, shape, tree, budget)
            stage = 'value-budget'
            refs, counter = [], [0]
            converted = portable(data, refs, counter=counter, max_values=budget)
        except (ValueError, KeyError, IndexError, TypeError, OverflowError, struct.error, EOFError) as error:
            if isinstance(error, LayoutReadError):
                stage = error.stage
            failures[stage] += 1
            row['layoutFailure'] = dict(stage=stage, detail=str(error)[:250])
            continue
        shapes[shape_id] = shape
        declaration_id = spec['metadata']['sha256'] + '/' + str(proof['typeDefinitionIndex'])
        evidence[declaration_id] = proof
        row.update(status='parsed', typeTreeSource='il2cpp-field-metadata', reconstructedSchemaId=shape_id,
                   schemaProvenance=dict(identity=list(identity), sourceManifestSha256=job['sourceManifestSha256'],
                                         resourceSha256=resource_hash, script={k:script[k] for k in ('file','pathId','rawSha256')},
                                         declarationId=declaration_id),
                   semanticValidation=dict(status='passed', header='independent-native-prefix', fields='managed-declarations',
                                           fieldValues='two-reader-match', byteIdenticalRoundtrip=True, writable=False),
                   data=converted, name=data.get('m_Name'), references=refs, fieldByteRanges=ranges)
        for name in ('nativePrefix', 'requiredSchemaIdentity', 'error', 'referenceCoverage'):
            row.pop(name, None)
        row['parseMetrics'].update(containerValuesBefore=document['parseUsage']['inlineValues'], inlineValues=counter[0])
        document['parseUsage']['inlineValues'] += counter[0]
    document['reconstructedSchemas'] = shapes
    document['il2cppLayoutEvidence'] = evidence
    parsed = len(rows) - sum(failures.values())
    document['summary']['parsed'] += parsed
    document['summary']['unparsed'] -= parsed
    document['summary'].update(il2cppLayoutParsed=parsed, il2cppLayoutUnparsed=len(rows)-parsed,
                               il2cppLayoutFailureStages=dict(failures))
