import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image


path = Path(__file__).resolve().parents[1]/'plugin/skills/grea-develop/assets/unity-ui-scenarios/verify_progress_pixels.py'
spec = importlib.util.spec_from_file_location('verify_progress_pixels', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ProgressPixelsTest(unittest.TestCase):
    def test_fill_must_grow_from_left_and_match_the_expected_value(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cases = [('empty', 0, 0), ('quarter', 0, 4), ('reversed', 12, 16), ('static', 0, 12)]
            for name, start, stop in cases:
                image = Image.new('RGB', (16, 3), (30, 20, 10))
                image.paste((80, 200, 40), (start, 0, stop, 3))
                image.save(base/(name+'.png'))
            contract = dict(viewport=[16,3], scanline=[0,16,1], fillRGB=[80,200,40], trackRGB=[30,20,10],
                            channelTolerance=20, fractionTolerance=.04,
                            samples=[dict(file=name+'.png', expected=value) for name,value in
                                     [('empty',0),('quarter',.25),('reversed',.25),('static',0)]])
            config = base/'contract.json'
            config.write_text(json.dumps(contract))
            result = module.verify(config)
            self.assertEqual([s['passed'] for s in result['samples']], [True,True,False,False])
            self.assertEqual(result['status'], 'failed')
            contract['trackRGB'] = contract['fillRGB']
            config.write_text(json.dumps(contract))
            with self.assertRaisesRegex(ValueError, 'disjoint'):
                module.verify(config)
