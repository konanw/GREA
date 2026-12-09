import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from grea.features.asset.unity_audio import audio_extension, extract


def test_payload_signature_overrides_misleading_source_name():
    assert audio_extension(b'\x00\x00\x00\x18ftypmp42') == '.m4a'
    assert audio_extension(b'RIFF0000WAVE') == '.wav'
    assert audio_extension(b'OggSdata') == '.ogg'
    with pytest.raises(ValueError):
        audio_extension(b'')


def test_changed_bundle_refuses_before_output(tmp_path):
    bundle = tmp_path/'sound.ab'; bundle.write_bytes(b'changed')
    manifest = tmp_path/'manifest.json'
    manifest.write_text(json.dumps(dict(schemaVersion=1, files=[dict(path=str(bundle),bytes=7,sha256='0'*64)])))
    out = tmp_path/'output'
    args = SimpleNamespace(manifest=str(manifest), expected_manifest=hashlib.sha256(manifest.read_bytes()).hexdigest(), output=str(out))
    with pytest.raises(ValueError):
        extract(args)
    assert not out.exists()
