"""Recover Shader property names from Unity renderer material curve bindings."""
import json
import re
import zlib
from collections import defaultdict

_NAME = re.compile(r'[A-Za-z_][A-Za-z_0-9]*')
_MASK = 0x0FFFFFFF
_MATERIAL_BINDINGS = re.compile(
    rb'(?m)^      path: (\d+)\r?\n'
    rb'      attribute: (\d+)\r?\n'
    rb'      script: \{fileID: 0\}\r?\n'
    rb'      typeID: (\d+)\r?\n'
    rb'      customType: 22\r?\n'
    rb'      isPPtrCurve: 0\r?\n'
    rb'(?!      isIntCurve: [1-9])')
_PLACEHOLDER = re.compile(
    rb'(?m)^(    attribute: )material\.path_0x([0-9A-Fa-f]{1,8})_\w+(\r?\n)'
    rb'    path:([^\r\n]*)\r?\n    classID: (\d+)\r?$')


def property_bindings(properties):
    """Build exact packed IDs from source Shader declarations, dropping CRC collisions."""
    candidates = defaultdict(set)
    for prop in properties:
        name, kind = prop['m_Name'], prop['m_Type']
        if not _NAME.fullmatch(name):
            continue
        if kind in (0, 1):
            prefix, channels = (4, 'rgba') if kind == 0 else (0, 'xyzw')
        elif kind == 4 and prop['m_DefTexture']['m_TexDim'] == 2:
            name += '_ST'
            prefix, channels = 0, 'xyzw'
        elif kind in (2, 3):
            prefix, channels = 8, ''
        else:
            continue
        base = zlib.crc32(name.encode()) & _MASK
        for lane, channel in enumerate(channels or ('',)):
            identifier = base | ((prefix + lane) << 28)
            name_with_channel = name + ('.' + channel if channel else '')
            candidates[identifier].add(name_with_channel)
    return {key: 'material.' + next(iter(names)) for key, names in candidates.items() if len(names) == 1}


def renderer_bindings(raw):
    """Read serialized renderer material slots as (path CRC, packed property ID, class ID)."""
    return {(int(path), int(attribute), int(cls))
            for path, attribute, cls in _MATERIAL_BINDINGS.findall(raw)}


def restore(raw, property_names, *, source_bindings=None):
    """Keep the original curve values and compiled renderer binding IDs.

    When projecting onto an existing clip, pass the tuples read from the
    corresponding source clip. An empty set authorizes no replacements.
    """
    if not property_names or not _PLACEHOLDER.search(raw):
        return raw, []
    bindings = renderer_bindings(raw)
    if source_bindings is not None:
        bindings.intersection_update(source_bindings)
    changes = []

    def replace(match):
        attribute = int(match[2], 16)
        name = property_names.get(attribute)
        if not name:
            return match[0]
        path = match[4].strip()
        if path.startswith(b'"'):
            try:
                path = json.loads(path).encode()
            except ValueError:
                return match[0]
        if synthetic := re.fullmatch(rb'path_0x([0-9A-Fa-f]{1,8})_\w+', path):
            path_hash = int(synthetic[1], 16)
        else:
            path_hash = zlib.crc32(path)
        cls = int(match[5])
        if (path_hash, attribute, cls) not in bindings:
            return match[0]
        changes.append(dict(pathHash=path_hash, attribute=attribute, classId=cls, property=name))
        return match[1] + name.encode() + match[0][match.start(3) - match.start():]

    return _PLACEHOLDER.sub(replace, raw), changes
