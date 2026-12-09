"""Validate explicit Unity bundle manifests before creating extraction outputs."""
import hashlib
import json
from grea.kernel.io import safe


def pinned_bundles(manifest, expected):
    manifest = safe(manifest)
    if manifest.stat().st_size > 8 * 1024**2:
        raise ValueError('Bundle manifest exceeds 8 MiB')
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('Bundle manifest SHA differs from its pin')
    doc = json.loads(raw)
    files = doc.get('files')
    if doc.get('schemaVersion') != 1 or not isinstance(files, list) or not 1 <= len(files) <= 2000:
        raise ValueError('Expected 1..2000 explicitly pinned bundles')
    sources, seen, total = [], set(), 0
    for row in files:
        path = safe(manifest.parent / row['path'])
        if path in seen or not path.is_file() or not 0 < path.stat().st_size <= 128 * 1024**2:
            raise ValueError('Invalid or duplicate source bundle')
        seen.add(path)
        data = path.read_bytes()
        total += len(data)
        if total > 1024**3 or len(data) != row['bytes'] or hashlib.sha256(data).hexdigest() != row['sha256']:
            raise ValueError('Bundle bytes differ from declared identity or exceed budget')
        sources.append((path, row))
    return manifest, sources
