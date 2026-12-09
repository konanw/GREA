import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from PIL import Image
from grea.brand_assets import validate_asset, validate_interface, validate_skill_interfaces, SKILLS

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
import build_plugin
import repository.test_plugin_bundle as bundle_tests
import repository.test_skill_distribution as skill_tests


def png():
    image=Image.new('RGBA',(64,64));image.paste((30,220,170,255),(8,8,56,56));stream=io.BytesIO();image.save(stream,format='PNG');return stream.getvalue()


class BrandTests(unittest.TestCase):
    def test_five_skill_icon_closures_use_exact_brand_assets(self):
        self.assertEqual(validate_skill_interfaces(lambda name:(ROOT/name).read_bytes()),list(SKILLS))

    def test_skill_icon_escape_missing_or_changed_asset_refused(self):
        for case in ('escape','missing','changed'):
            def read(name):
                data=(ROOT/name).read_bytes()
                if name=='plugin/skills/grea/agents/openai.yaml' and case=='escape':
                    return data.replace(b'./assets/icon_64.png',b'../assets/icon_64.png')
                if name=='plugin/skills/grea/assets/icon_64.png':
                    if case=='missing':raise FileNotFoundError(name)
                    if case=='changed':return png()
                return data
            with self.subTest(case=case),self.assertRaises(ValueError):
                validate_skill_interfaces(read)

    def test_narrow_asset_validation(self):
        self.assertEqual(validate_asset('plugin/assets/icon_64.png',png())['width'],64)
        for name,data in [('plugin/assets/anything.png',png()),('elsewhere/icon_64.png',png()),('plugin/assets/icon_64.png',png()+b'executable'),('plugin/assets/logo_dark.svg',b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>')]:
            with self.subTest(name=name),self.assertRaises(ValueError):validate_asset(name,data)

    def test_both_package_roots_and_manifest_paths(self):
        source=skill_tests.SkillDistributionTests().source();manifest=json.loads(source['plugin/.codex-plugin/plugin.json'][0]);manifest['interface']={'composerIcon':'./assets/icon_64.png','logo':'./assets/icon_64.png','brandColor':'#20C8A0'};source['plugin/.codex-plugin/plugin.json']=(json.dumps(manifest).encode(),0o100644);source['plugin/assets/icon_64.png']=(png(),0o100644)
        full=bundle_tests.PluginBundleTests().source_fixture();full['plugin/assets/icon_64.png']=(png(),0o100644);m=json.loads(full['plugin/.codex-plugin/plugin.json'][0]);m['interface']=manifest['interface'];full['plugin/.codex-plugin/plugin.json']=(json.dumps(m).encode(),0o100644)
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve()/'中文 moved plugin';build_plugin.write_product(full,root)
            actual=json.loads((root/'.codex-plugin/plugin.json').read_text());self.assertEqual(actual['interface']['composerIcon'],'./plugin/assets/icon_64.png');validate_interface(actual,lambda p:(root/p).read_bytes())
