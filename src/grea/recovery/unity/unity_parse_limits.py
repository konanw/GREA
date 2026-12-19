"""Versioned, bounded parser policy and complete reader implementation identity."""
import hashlib
from pathlib import Path

DEFAULT_OBJECT_VALUES=250_000
DEFAULT_CONTAINER_VALUES=8_000_000
MAX_DOCUMENT_BYTES=128*1024**2
MAX_DOCUMENT_NODES=64_000_000


def parse_limits(value=None):
    value=value or {}
    if not isinstance(value,dict) or set(value)-{'objectValues','containerValues'}:
        raise ValueError('Expected objectValues/containerValues parse limits')
    result=dict(objectValues=value.get('objectValues',DEFAULT_OBJECT_VALUES),containerValues=value.get('containerValues',DEFAULT_CONTAINER_VALUES))
    for key,maximum in [('objectValues',1_000_000),('containerValues',16_000_000)]:
        if type(result[key]) is not int or not 1<=result[key]<=maximum:raise ValueError(key+' limit must be 1..'+str(maximum))
    return result


def reader_fingerprint():
    root=Path(__file__).parents[1];h=hashlib.sha256()
    for name in ('sources/unity_worker.py','sources/unity_dds.py','unity/unity_texture_selection.py','unity/unity_parse_limits.py',
                 'unity/unity_payloads.py','unity/unity_semantics.py','unity/unity_source_formats.py','unity/unity_67_source.py',
                 '../kernel/unityfs_layout.py','../kernel/unity_serialized_layout.py','unity/unity_events.py','unity/unity_stripped_layouts.py',
                 'code/wasm/il2cpp_serialization.py','code/wasm/il2cpp_images.py','code/wasm/wasm_metadata.py',
                 'code/wasm/wasm_memory_image.py','code/wasm/wasm_code_sources.py','code/wasm/unity_method_overlay.py'):
        h.update(name.encode()+b'\0');h.update((root/name).read_bytes())
    return h.hexdigest()
