"""Read serialized Unity Shader objects (class 48) and their GLES subprograms.

Two pinned source forms are accepted:

* a text-serialized Shader asset (``--- !u!48``) whose ``m_ParsedForm`` and
  compressed program blob are written as Unity YAML;
* a Shader object read from an AssetBundle through UnityPy's type tree.

Both are normalized to the same ``form`` dictionary consumed by
``unity_gles_shader.shaderlab`` and a ``blob`` dictionary holding the
per-platform segmented, LZ4-compressed program tables.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
from pathlib import Path

GLES_PLATFORMS = {9: 4, 5: 5}  # serialized platform -> GpuProgramType of its programs
STRING_FIELDS = {'m_Name', 'm_Description', 'm_DefaultName', 'm_UseName', 'name', 'm_CustomEditorName',
                 'm_FallbackName', 'm_StatusMessage', 'm_KeywordFlags', 'm_ParameterBlobIndices',
                 'm_SerializedKeywordStateMask', 'm_Requirements'}
STRING_LISTS = {'m_Attributes', 'm_KeywordNames', 'm_LocalKeywordNames', 'm_BuiltinKeywords'}
_INT = re.compile(r'[-+]?\d+')
_FLOAT = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[-+]?(?:inf|Infinity)|NaN')


class UnityYamlError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Minimal Unity YAML reader (block mappings/sequences, flow {} [] and scalars)

def _scalar(text):
    text = text.strip()
    if text.startswith("'"):
        if not text.endswith("'") or len(text) < 2:
            raise UnityYamlError('Unterminated single-quoted scalar')
        return text[1:-1].replace("''", "'")
    if text.startswith('"'):
        if not text.endswith('"') or len(text) < 2:
            raise UnityYamlError('Unterminated double-quoted scalar')
        return json.loads(text)
    return text


def _split_flow(body):
    items, depth, quote, start = [], 0, None, 0
    for i, c in enumerate(body):
        if quote:
            if c == quote:
                quote = None
        elif c in '\'"':
            quote = c
        elif c in '{[':
            depth += 1
        elif c in '}]':
            depth -= 1
        elif c == ',' and depth == 0:
            items.append(body[start:i])
            start = i + 1
    tail = body[start:]
    if tail.strip():
        items.append(tail)
    return [i.strip() for i in items]


def _flow(text):
    text = text.strip()
    if text.startswith('{') and text.endswith('}'):
        out = {}
        for item in _split_flow(text[1:-1]):
            key, _, value = item.partition(':')
            out[_scalar(key)] = _flow(value)
        return out
    if text.startswith('[') and text.endswith(']'):
        return [_flow(item) for item in _split_flow(text[1:-1])]
    return _scalar(text)


def _key_value(text):
    """Split ``key: value`` outside quotes; return None for a bare scalar."""
    if text.startswith(("'", '"')):
        quote = text[0]
        i = 1
        while i < len(text):
            if text[i] == quote:
                if quote == "'" and text[i + 1:i + 2] == "'":
                    i += 2
                    continue
                break
            i += 1
        rest = text[i + 1:]
        if rest.startswith(':') and (len(rest) == 1 or rest[1] == ' '):
            return _scalar(text[:i + 1]), rest[1:].strip()
        return None
    match = re.match(r'([^:\s{}\[\],][^:]*?):(?:\s+(.*))?$', text)
    if not match:
        return None
    return match[1], (match[2] or '').strip()


def _lines(text):
    rows = []
    for raw in text.splitlines():
        if not raw.strip() or raw.startswith(('%', '---')):
            continue
        indent = len(raw) - len(raw.lstrip(' '))
        rows.append((indent, raw.strip()))
    return rows


def _continuations(rows, i, indent, value):
    """Join folded plain/quoted scalars written on deeper continuation lines."""
    while i < len(rows) and rows[i][0] > indent and _key_value(rows[i][1]) is None \
            and not rows[i][1].startswith('- ') and rows[i][1] != '-':
        value += ' ' + rows[i][1]
        i += 1
    return value, i


def _value(rows, i, indent, inline):
    """Parse the value of a key or sequence item whose text after ':' is ``inline``."""
    if inline:
        inline, i = _continuations(rows, i, indent, inline)
        return _flow(inline), i
    if i < len(rows):
        child_indent, child = rows[i]
        if child_indent > indent:
            return _block(rows, i, child_indent)
        if child_indent == indent and (child.startswith('- ') or child == '-'):
            return _block(rows, i, indent)
    return '', i


def _block(rows, i, indent):
    if rows[i][1].startswith('- ') or rows[i][1] == '-':
        out = []
        while i < len(rows) and rows[i][0] == indent and (rows[i][1].startswith('- ') or rows[i][1] == '-'):
            item = rows[i][1][2:].strip() if rows[i][1] != '-' else ''
            item_indent = indent + 2
            # "- - x" nests a sequence; "- key: v" starts a mapping at indent+2.
            if not item:
                i += 1
                value = ''
                if i < len(rows) and rows[i][0] > indent:
                    value, i = _block(rows, i, rows[i][0])
                out.append(value)
                continue
            rows[i] = (item_indent, item)
            if item.startswith('- ') or _key_value(item) is not None:
                value, i = _block(rows, i, item_indent)
            else:
                value, i = _value(rows, i + 1, indent, item)
            out.append(value)
        return out, i
    out = {}
    while i < len(rows) and rows[i][0] == indent:
        pair = _key_value(rows[i][1])
        if pair is None:
            raise UnityYamlError(f'Expected mapping key: {rows[i][1][:60]}')
        key, inline = pair
        out[key], i = _value(rows, i + 1, indent, inline)
    if i < len(rows) and rows[i][0] > indent:
        raise UnityYamlError(f'Unexpected indentation: {rows[i][1][:60]}')
    return out, i


def load_unity_yaml_object(text):
    """Return ``(class_id, document)`` for a single-object Unity YAML file."""
    header = re.search(r'^--- !u!(\d+) &(-?\d+)', text, re.M)
    if not header:
        raise UnityYamlError('Missing Unity object header')
    if len(re.findall(r'^--- !u!', text, re.M)) != 1:
        raise UnityYamlError('Expected exactly one serialized object')
    rows = _lines(text[header.end():])
    if not rows:
        raise UnityYamlError('Empty Unity object')
    document, end = _block(rows, 0, rows[0][0])
    if end != len(rows):
        raise UnityYamlError('Trailing Unity YAML content')
    return int(header[1]), document


# ---------------------------------------------------------------------------
# Normalization

def _typed(value, key=None):
    if isinstance(value, dict):
        if key == 'm_Tags' and isinstance(value.get('tags'), dict):
            return {'tags': [[str(k), str(v)] for k, v in value['tags'].items()]}
        return {k: _typed(v, k) for k, v in value.items()}
    if isinstance(value, list):
        if key in STRING_LISTS:
            return [str(v) for v in value]
        return [_typed(v) for v in value]
    if key in STRING_FIELDS or not isinstance(value, str):
        return value
    if key == 'm_KeywordIndices':
        return _hex_array(value, 'H')
    if _INT.fullmatch(value):
        return int(value)
    if _FLOAT.fullmatch(value):
        return float(value)
    return value


def _hex_array(value, code):
    if value in ('', None):
        return []
    if isinstance(value, list):
        return [int(v) for v in value]
    data = bytes.fromhex(value)
    size = struct.calcsize('<' + code)
    if len(data) % size:
        raise UnityYamlError('Misaligned hex array')
    return list(struct.unpack('<' + code * (len(data) // size), data))


def _hex_nested(value):
    return [_hex_array(v, 'I') for v in (value or [])]


def _tags_as_pairs(form):
    """UnityPy writes tag maps as pair lists; keep that shape for both sources."""
    def walk(node, key=None):
        if isinstance(node, dict):
            if key == 'm_Tags' and isinstance(node.get('tags'), list):
                node['tags'] = [[str(k), str(v)] for k, v in node['tags']]
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(form)
    return form


def from_text_asset(path):
    """Read a text-serialized Shader asset file into ``(form, blob)``."""
    return from_text_asset_text(Path(path).read_text(encoding='utf-8'))


def from_text_asset_text(text):
    """Read text-serialized Shader YAML into ``(form, blob)``."""
    class_id, document = load_unity_yaml_object(text)
    if class_id != 48 or 'Shader' not in document:
        raise UnityYamlError('Not a serialized Shader object')
    shader = document['Shader']
    if not isinstance(shader.get('m_ParsedForm'), dict):
        raise UnityYamlError('Serialized Shader lacks m_ParsedForm')
    form = _typed(shader['m_ParsedForm'])
    blob = dict(platforms=_hex_array(shader.get('platforms'), 'I'),
                offsets=_hex_nested(shader.get('offsets')),
                compressedLengths=_hex_nested(shader.get('compressedLengths')),
                decompressedLengths=_hex_nested(shader.get('decompressedLengths')),
                compressedBlob=bytes.fromhex(shader.get('compressedBlob') or ''))
    return form, blob


def from_bundle_object(obj):
    """Read a UnityPy Shader object into ``(form, blob)`` with plain JSON values."""
    tree = obj.read_typetree()
    form = _tags_as_pairs(json.loads(json.dumps(tree['m_ParsedForm'], default=list)))
    blob = dict(platforms=[int(p) for p in tree['platforms']],
                offsets=[[int(x) for x in v] for v in tree['offsets']],
                compressedLengths=[[int(x) for x in v] for v in tree['compressedLengths']],
                decompressedLengths=[[int(x) for x in v] for v in tree['decompressedLengths']],
                compressedBlob=bytes(tree['compressedBlob']))
    return form, blob


def referenced_programs(form, gpu):
    return sorted({v['m_BlobIndex'] for sub in form.get('m_SubShaders', [])
                   for shader_pass in sub.get('m_Passes', [])
                   for group in shader_pass.get('progVertex', {}).get('m_PlayerSubPrograms', [])
                   for v in group if v.get('m_GpuProgramType') == gpu})


def program_platforms(form, blob):
    """Serialized GLES platforms whose programs the form references (GLES3 first)."""
    return [platform for platform in (9, 5)
            if platform in blob['platforms'] and referenced_programs(form, GLES_PLATFORMS[platform])]


def _platform_programs(form, blob, platform):
    from UnityPy.helpers import CompressionHelper
    from UnityPy.streams import EndianBinaryReader
    from UnityPy.export.ShaderConverter import ShaderSubProgram

    index = blob['platforms'].index(platform)
    segments = [CompressionHelper.decompress_lz4(bytes(blob['compressedBlob'][start:start + length]), size)
                for start, length, size in zip(blob['offsets'][index], blob['compressedLengths'][index],
                                               blob['decompressedLengths'][index], strict=True)]
    if not segments or len(segments[0]) < 4:
        raise ValueError('Missing GLES subprogram table')
    table = segments[0]
    count = struct.unpack_from('<I', table)[0]
    if 4 + count * 12 > len(table):
        raise ValueError('Truncated GLES subprogram table')
    result = {}
    for program in referenced_programs(form, GLES_PLATFORMS[platform]):
        if not 0 <= program < count:
            raise ValueError('GLES program index outside source table')
        offset, length, segment = struct.unpack_from('<III', table, 4 + program * 12)
        if segment >= len(segments) or offset + length > len(segments[segment]):
            raise ValueError('GLES subprogram outside source segment')
        reader = EndianBinaryReader(segments[segment][offset:offset + length], endian='<')
        code = bytes(ShaderSubProgram(reader).m_ProgramCode).decode('utf8').rstrip('\x00')
        if '#ifdef VERTEX' not in code or '#ifdef FRAGMENT' not in code:
            raise ValueError('Referenced subprogram lacks combined GLES source')
        result[program] = code
    return result


def extract_programs(form, blob):
    """Decompress only referenced GLES subprograms: ``{gpu_program_type: {blob_index: code}}``.

    Blob indices are per platform. Some table entries are sentinels rather than
    GLSL; reading unreferenced records can consume neighbours and manufacture
    corrupt programs.
    """
    platforms = program_platforms(form, blob)
    if not platforms:
        raise ValueError('No referenced GLES program in serialized shader')
    return {GLES_PLATFORMS[p]: _platform_programs(form, blob, p) for p in platforms}


def _canonical(node):
    if isinstance(node, dict):
        return {k: _canonical(v) for k, v in sorted(node.items()) if k not in ('gpuProgramID', 'serializedVersion')}
    if isinstance(node, list):
        return [_canonical(v) for v in node]
    if isinstance(node, bool):
        return int(node)
    if isinstance(node, float):
        # Text assets print float32 shortest-form; type trees widen to float64.
        node = struct.unpack('<f', struct.pack('<f', node))[0]
        return int(node) if node.is_integer() else repr(node)
    return node


def authored_form(form):
    """Authored ShaderLab fields shared by every serializer version, numerically canonical.

    Serializer versions add editor hashes, platform lists and package metadata;
    program lists depend on whether a container kept compiled code.
    """
    return _canonical(dict(
        name=form['m_Name'], props=form['m_PropInfo']['m_Props'], keywords=form.get('m_KeywordNames', []),
        editor=form.get('m_CustomEditorName', ''), fallback=form.get('m_FallbackName', ''),
        subShaders=[dict(tags=sub['m_Tags'], lod=sub['m_LOD'],
                         passes=[dict(type=p.get('m_Type', 0), use=p.get('m_UseName', ''), state=p['m_State'])
                                 for p in sub['m_Passes']])
                    for sub in form['m_SubShaders']]))


def form_identity(form):
    """Digest of ``authored_form``: equal for two serialized copies of one shader."""
    payload = json.dumps(authored_form(form), sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def write_source(form, programs, output):
    """Write the ``form.json`` + ``<blobIndex>.glsl`` layout read by reconstruct-gles-shader.

    GLES2 programs go to ``gles2/`` when the form also references GLES3 programs.
    """
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    (output / 'form.json').write_text(json.dumps(form, indent=1, ensure_ascii=False), newline="\n")
    for gpu, codes in programs.items():
        folder = output / 'gles2' if gpu == 5 and 4 in programs else output
        folder.mkdir(exist_ok=True)
        for index, code in codes.items():
            (folder / f'{index}.glsl').write_text(code, newline="\n")
    return output
