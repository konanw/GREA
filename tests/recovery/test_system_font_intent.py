import tempfile
import unittest
from pathlib import Path
from .fixtures import fixture, normal, PREFAB
from grea.recovery.io import write_json
from grea.recovery.sources.bundle import inspect
from grea.recovery.sources.compiled import ParseError
from grea.recovery.normalize import component_ir, normalize


class SystemFontIntentTests(unittest.TestCase):
    def test_family_aliases_are_preserved_and_conflicts_rejected(self):
        item, _ = component_ir('source', 2, {'__type__': 'cc.Label', 'fontFamily': 'Example Family'})
        self.assertEqual(item['fontFamily'], 'Example Family')
        self.assertEqual(item['fontFamilyEvidence'], 'serialized')
        with self.assertRaises(ParseError):
            component_ir('source', 2, {'__type__': 'cc.Label', 'fontFamily': 'A', '_N$fontFamily': 'B'})

