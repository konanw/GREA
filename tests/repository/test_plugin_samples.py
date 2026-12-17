"""The self-made packages for the installed-plugin checks hold what those checks expect."""
import io
import json
from pathlib import Path
import sys
import wave

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import plugin_samples as samples


def test_unity_bundle_reads_back_with_its_content(tmp_path):
    UnityPy = pytest.importorskip('UnityPy')
    samples.unity_bundle(tmp_path / 'sample.bundle')
    raw = (tmp_path / 'sample.bundle').read_bytes()
    samples.unity_bundle(tmp_path / 'again.bundle')
    assert raw == (tmp_path / 'again.bundle').read_bytes()

    environment = UnityPy.load(raw)
    found = {item.type.name: item.read() for item in environment.objects}
    assert found.keys() == {'AssetBundle', 'GameObject', 'Transform', 'Texture2D', 'TextAsset', 'AudioClip'}
    assert found['Transform'].object_reader.read_typetree()['m_LocalPosition'] == samples.POSITION
    image = found['Texture2D'].image
    assert image.size == (8, 8) and image.convert('RGBA').getcolors() == [(64, samples.COLOR)]
    assert json.loads(found['TextAsset'].m_Script) == samples.TABLE
    (name, sound), = found['AudioClip'].samples.items()
    with wave.open(io.BytesIO(sound)) as clip:
        assert name == 'Tone.wav' and (clip.getnchannels(), clip.getframerate()) == (1, samples.RATE)
        assert clip.readframes(clip.getnframes()) == samples.TONE
    assert set(environment.container.keys()) == {'assets/sample/' + name for name in (
        'coin.png', 'pricetable.json', 'sample.prefab', 'tone.wav')}


def test_cocos_package_has_one_picture_as_astc_only(tmp_path):
    decoder = pytest.importorskip('texture2ddecoder')
    samples.cocos_package(tmp_path / 'shop')
    astc, = (tmp_path / 'shop').rglob('*.astc')
    assert not astc.with_suffix('.png').exists() and len(list((tmp_path / 'shop').rglob('*.png'))) == 5
    raw = astc.read_bytes()
    width, height = (int.from_bytes(raw[i:i + 3], 'little') for i in (7, 10))
    red, green, blue, alpha = samples.COLOR
    assert decoder.decode_astc(raw[16:], width, height, 4, 4) == bytes((blue, green, red, alpha)) * (width * height)
