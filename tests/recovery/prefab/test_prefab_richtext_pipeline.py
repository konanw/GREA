import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from grea.recovery import io
from grea.recovery.prefab.prefab_richtext_pipeline import _selected_richtext_components, enrich


class RichTextPipelineSelectionTests(unittest.TestCase):
    def test_creator3_nested_component_uses_resolved_instance_override(self):
        with TemporaryDirectory() as tmp:
            manifest=Path(tmp)/'source.json'
            io.write_json(manifest, {'assets': [{'sourceId':'bundle:base','document':{'instances':[]}}]})
            io.finish(manifest.parent, {'diagnostics':[]})
            source={'__type__':'cc.RichText','_string':'<b>instance</b>','_fontSize':26,'_lineHeight':31,'_maxWidth':120}
            component=dict(type='cc.RichText', sourceId='bundle:base#1/instance/template#6/components/0',
                           node='bundle:base#1/instance/template#6',sourceData=source)
            enrich(dict(components=[component],sourceManifestPath=str(manifest),sourceManifestSha256=io.sha(manifest.read_bytes()),
                        sourceProfile='cocos-3.4.1-bundle'))
            self.assertEqual(component['text'],'<b>instance</b>')
            self.assertEqual((component['fontSize'],component['lineHeight'],component['wrap']),(26,31,True))
            self.assertEqual(component['sourceRichText'],source)
            self.assertIsNot(component['sourceRichText'],source)

    def setUp(self):
        self.a = {"type": "cc.RichText", "sourceId": "asset#1"}
        self.b = {"type": "cc.RichText", "sourceId": "asset#2"}
        self.other = {"type": "cc.Label", "sourceId": "asset#3"}
        self.plan = {"components": [self.a, self.b, self.other]}

    def test_default_selects_all_richtext_components(self):
        self.assertEqual(_selected_richtext_components(self.plan, None), [self.a, self.b])

    def test_explicit_selection_only_binds_named_source_richtext(self):
        self.assertEqual(_selected_richtext_components(self.plan, ["asset#2"]), [self.b])

    def test_explicit_selection_rejects_unknown_or_nontype_sources(self):
        for selection in (["missing"], ["asset#3"], ["asset#1", "asset#1"], [1]):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                _selected_richtext_components(self.plan, selection)


if __name__ == "__main__":
    unittest.main()
