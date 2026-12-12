"""Recover an explicitly declared length-prefixed UTF-8 JSON wire format."""
import json
import re

from ..io import sha
from ..sources.compiled import budget


CODEC = 'u32le-xor16-utf8-json'


def validate(profile):
    if (not isinstance(profile, dict) or profile.get('codec') != CODEC
            or type(profile.get('mask')) is not int or not 0 <= profile['mask'] <= 65535
            or not isinstance(profile.get('trailerHex'), str)
            or not re.fullmatch(r'(?:[0-9a-f]{2}){0,16}', profile['trailerHex'])
            or not isinstance(profile.get('bundle'), str) or not profile['bundle']
            or not isinstance(profile.get('logicalPrefix'), str)
            or not re.fullmatch(r'configs?/(?:[\w-]+/)*', profile['logicalPrefix'], re.IGNORECASE)):
        raise ValueError('Invalid declared binary JSON frame')
    evidence = profile.get('evidence')
    keys = profile.get('logicalKeys', [])
    bundles = profile.get('additionalBundles', [])
    if (not isinstance(bundles,list) or len(bundles)>16
            or any(not isinstance(b,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',b) for b in bundles)
            or len(set(bundles))!=len(bundles)):
        raise ValueError('Expected bounded explicit additional source bundles for the JSON frame')
    if (not isinstance(keys, list) or len(keys) > 256
            or any(not isinstance(k, str) or not re.fullmatch(r'[\w-]+(?:/[\w-]+)*', k) for k in keys)):
        raise ValueError('Expected bounded explicit asset keys for the JSON frame')
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 8:
        raise ValueError('JSON framing requires 1..8 source evidence pins')
    for pin in evidence:
        if (not isinstance(pin, dict) or not isinstance(pin.get('path'), str) or not pin['path']
                or not re.fullmatch('[0-9a-f]{64}', str(pin.get('sha256')))):
            raise ValueError('Expected a source path and SHA-256 for the JSON frame')
    return profile


def matches(profile, bundle, key):
    return (profile is not None and bundle in (profile['bundle'], *profile.get('additionalBundles', []))
            and (key.startswith(profile['logicalPrefix']) or key in profile.get('logicalKeys', ())))


def verify_evidence(profile, sources, read_source):
    validate(profile)
    for pin in profile['evidence']:
        row = sources.get(pin['path'])
        if (not row or row['sha256'] != pin['sha256']
                or sha(read_source(row)) != pin['sha256']):
            raise ValueError('JSON frame evidence differs from input: ' + pin['path'])


def xor_bytes(data, mask):
    key = mask.to_bytes(2, 'little')
    return bytes(byte ^ key[index % 2] for index, byte in enumerate(data))


def encode(payload, profile):
    mask = profile['mask']
    header = bytes(b ^ (mask & 255) for b in len(payload).to_bytes(4, 'little'))
    return header + xor_bytes(payload, mask) + bytes.fromhex(profile['trailerHex'])


def decode(raw, profile):
    mask = profile['mask']
    trailer = bytes.fromhex(profile['trailerHex'])
    if not 4 <= len(raw) <= 64 * 1024**2:
        raise ValueError('JSON frame size outside 4 bytes..64 MiB')
    size = int.from_bytes(bytes(b ^ (mask & 255) for b in raw[:4]), 'little')
    if size + 4 + len(trailer) != len(raw) or raw[size + 4:] != trailer:
        raise ValueError('JSON frame length or trailer mismatch')
    payload = xor_bytes(raw[4:4 + size], mask)

    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError('Duplicate JSON object key in frame')
        return result

    try:
        data = json.loads(payload.decode('utf-8'), object_pairs_hook=pairs)
    except RecursionError as error:
        raise ValueError('JSON frame nesting too deep') from error
    if not isinstance(data, (dict, list)):
        raise ValueError('Expected a JSON object or array in the frame')
    budget(data, max_nodes=2_000_000)
    return data, payload
