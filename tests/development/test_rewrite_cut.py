import json
import shutil
import tempfile
import unittest
from pathlib import Path

from grea.development.rewrite import cut
from grea.kernel.errors import DevelopmentError

GUIDS = dict(host='1' * 32, engine='2' * 32, stage='3' * 32, keep='4' * 32, asm='5' * 32)


def _meta(path, guid):
    Path(str(path) + '.meta').write_text(f'fileFormatVersion: 2\nguid: {guid}\n', encoding='utf-8')


def _write(root, rel, text, guid=None):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    if guid:
        _meta(path, guid)
    return path


def _project(root):
    _write(root, 'Assets/Scripts/Host/Old.Host.asmdef', json.dumps(dict(name='Old.Host')), GUIDS['asm'])
    _write(root, 'Assets/Scripts/Host/Host.cs', 'class Host {}\n', GUIDS['host'])
    # A folder named like Unity's own Library is ordinary content here.
    _write(root, 'Assets/Scripts/Host/Engine/Library/Engine.cs', 'class Engine {}\n', GUIDS['engine'])
    _write(root, 'Assets/Scripts/Feature/Ports/Port.cs', 'class Port {}\n', 'a' * 32)
    _write(root, 'Assets/Scripts/Runtime/Stage.cs', 'class Stage : UnityEngine.MonoBehaviour {}\n', GUIDS['stage'])
    _write(root, 'Assets/Scripts/Runtime/Keep.cs', 'class Keep {}\n', GUIDS['keep'])
    _write(root, 'Assets/Scripts/Runtime/Old.Host.asmref', json.dumps(dict(reference='GUID:' + GUIDS['asm'])), 'b' * 32)
    _write(root, 'Assets/Scripts/App/App.asmdef', json.dumps(dict(name='App', references=['Old.Host', 'Other'])), 'c' * 32)
    for folder in ('Assets/Scripts/Host', 'Assets/Scripts/Host/Engine', 'Assets/Scripts/Host/Engine/Library',
                   'Assets/Scripts/Feature', 'Assets/Scripts/Feature/Ports'):
        _meta(root / folder, 'd' * 32)
    _write(root, 'Assets/Content/Window.prefab',
            f'--- !u!114 &1\nMonoBehaviour:\n  m_Script: {{fileID: 11500000, guid: {GUIDS["stage"]}, type: 3}}\n')


MANIFEST = dict(delete=['Assets/Scripts/Host', 'Assets/Scripts/**/Ports', 'Assets/Scripts/Runtime'],
                keep=['Assets/Scripts/Runtime/Keep.cs', 'Assets/Scripts/Runtime/Old.Host.asmref'],
                assemblies=[dict(folder='Assets/Scripts/Kept', name='Kept.Runtime', references=[])],
                retarget={'Old.Host': 'Kept.Runtime'})


class CutTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        _project(self.root)

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_a_script_assets_still_use_stops_the_cut(self):
        with self.assertRaises(DevelopmentError) as raised:
            cut.apply(self.root, MANIFEST, assets=[self.root / 'Assets/Content'])
        self.assertIn('Stage.cs', str(raised.exception))
        self.assertTrue((self.root / 'Assets/Scripts/Host/Host.cs').exists())

    def test_cut_deletes_retargets_and_prunes(self):
        manifest = dict(MANIFEST, allowReferenced=['Assets/Scripts/Runtime/Stage.cs'])
        dry = cut.apply(self.root, manifest, assets=[self.root / 'Assets/Content'], dry_run=True)
        self.assertEqual(dry['deletedScripts'], 4)
        self.assertTrue((self.root / 'Assets/Scripts/Host/Host.cs').exists())
        result = cut.apply(self.root, manifest, assets=[self.root / 'Assets/Content'])
        self.assertEqual((result['deletedScripts'], result['status']), (4, 'ok'))
        self.assertEqual(result['allowedReferenced'], [dict(path='Assets/Scripts/Runtime/Stage.cs', uses=1)])
        scripts = self.root / 'Assets/Scripts'
        self.assertFalse((scripts / 'Host').exists() or Path(str(scripts / 'Host') + '.meta').exists())
        # The feature folder held only ports: it goes with its .meta.
        self.assertFalse((scripts / 'Feature').exists() or Path(str(scripts / 'Feature') + '.meta').exists())
        self.assertTrue((scripts / 'Runtime/Keep.cs.meta').exists())
        self.assertEqual(json.loads((scripts / 'Runtime/Old.Host.asmref').read_text())['reference'], 'Kept.Runtime')
        self.assertEqual(json.loads((scripts / 'App/App.asmdef').read_text())['references'], ['Kept.Runtime', 'Other'])
        self.assertEqual(json.loads((scripts / 'Kept/Kept.Runtime.asmdef').read_text())['name'], 'Kept.Runtime')
        self.assertTrue((scripts / 'Kept/Kept.Runtime.asmdef.meta').exists())
        again = cut.apply(self.root, manifest, assets=[self.root / 'Assets/Content'])
        self.assertEqual((again['deletedFiles'], again['changedAsmdefs'], again['retargetedAsmrefs']), (0, [], 0))

    def test_a_reference_to_a_deleted_assembly_without_successor_is_reported(self):
        manifest = dict(MANIFEST, allowReferenced=['Assets/Scripts/Runtime/Stage.cs'], retarget={})
        result = cut.apply(self.root, manifest, assets=[self.root / 'Assets/Content'])
        self.assertEqual(result['status'], 'dangling')
        self.assertIn(dict(path='Assets/Scripts/App/App.asmdef', reference='Old.Host'), result['danglingReferences'])


if __name__ == '__main__':
    unittest.main()
