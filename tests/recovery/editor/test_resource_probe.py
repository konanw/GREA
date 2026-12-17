import copy
import json
from pathlib import Path
import tempfile
import unittest
import uuid

from grea.recovery.io import finish,sha,write_json
from grea.recovery.editor.resource_probe import prepare_shader
from grea.recovery.sources.compiled import ParseError


class ResourceProbeTests(unittest.TestCase):
    def test_unknown_shader_preserves_source_without_an_approximate_adapter(self):
        with tempfile.TemporaryDirectory()as temp:
            r=Path(temp).resolve();project=r/'candidate';effect='assets/resources/Shaders/Fixture/EffectDescription.json'
            write_json(project/effect,dict(__type__='cc.EffectAsset',_name='builtin-2d-sprite',shaders=[]))
            write_json(project/'Analysis/Mappings/resource-catalog.json',dict(shaders=[dict(sourceId='unknown',files=[dict(path=effect,sha256=sha((project/effect).read_bytes()))])]))
            finish(project,dict(schemaVersion=1,targetProfile='cocos-3.8.8',diagnostics=[]));digest=sha((project/'manifest.json').read_bytes())
            with self.assertRaises(ParseError):prepare_shader(project,digest,'unknown',r/'probe')
            self.assertFalse((r/'probe').exists());self.assertEqual(digest,sha((project/'manifest.json').read_bytes()))
