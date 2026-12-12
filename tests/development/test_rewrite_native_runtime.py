import tempfile
import unittest
from pathlib import Path

from grea.development.rewrite import native_runtime

OLD = '''using V = Grea.Generated.Drafts.Source1.GreaJsValues_1;
namespace Grea
{
    public sealed class CreatorAnimationPlayback : UnityEngine.MonoBehaviour
    {
        public static void Open(string family) { }
    }
}
'''
STARTUP = '''namespace Boot
{
    static class Startup
    {
        static void Run(float dt, UnityEngine.GameObject go)
        {
            CreatorAnimationPlayback.Open("38");
            CreatorAnimationPlayback.Advance(dt);
            var held = (go.GetComponent<CreatorAnimationPlayback>())?.Source;
        }
    }
}
'''


class NativeRuntimeTests(unittest.TestCase):
    def project(self, root, startup=STARTUP):
        root = Path(root)
        anim = root / 'Assets/Scripts/Animation'
        anim.mkdir(parents=True)
        (anim / 'CreatorAnimationPlayback.cs').write_text(OLD, encoding='utf-8')
        (anim / 'CreatorAnimationPlayback.cs.meta').write_text('fileFormatVersion: 2\nguid: 0123\n', encoding='utf-8')
        (root / 'Assets/Scripts/Boot').mkdir()
        (root / 'Assets/Scripts/Boot/Startup.cs').write_text(startup, encoding='utf-8')
        return root, anim

    def test_replaces_the_component_keeps_its_meta_and_lists_host_uses(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, anim = self.project(tmp)
            dry = native_runtime.install(root, dry_run=True)
            self.assertEqual(dry['replaced'][0]['family'], '38')
            self.assertEqual((anim / 'CreatorAnimationPlayback.cs').read_text(), OLD)
            result = native_runtime.install(root, report_path=root / 'report.json')
            text = (anim / 'CreatorAnimationPlayback.cs').read_text()
            self.assertIn('public static bool Creator3 = true;', text)
            self.assertIn('public sealed class CreatorAnimationPlayback : MonoBehaviour', text)
            self.assertNotIn('GreaJsValues', text)
            self.assertEqual((anim / 'CreatorAnimationPlayback.cs.meta').read_text(), 'fileFormatVersion: 2\nguid: 0123\n')
            self.assertTrue((anim / 'CreatorAnimationStates.cs').is_file())
            self.assertIn('guid: ', (anim / 'CreatorAnimationStates.cs.meta').read_text())
            self.assertEqual(result['helpersAdded'], ['Assets/Scripts/Animation/CreatorAnimationStates.cs'])
            self.assertEqual(sorted(u['line'] for u in result['hostMemberUses']), [7, 8, 9])
            again = native_runtime.install(root)
            self.assertEqual((again['replaced'], again['helpersAdded']), ([], []))
            self.assertEqual(len(again['unchanged']), 1)

    def test_two_x_exports_keep_direct_sampling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, anim = self.project(tmp, STARTUP.replace('"38"', '"24"'))
            native_runtime.install(root)
            source = (anim / 'CreatorAnimationPlayback.cs').read_text()
            self.assertIn('public static bool Creator3;', source)
            self.assertIn('systems.Insert(scripts + 1, new PlayerLoopSystem', source)
            self.assertLess(source.index('AdvanceActions?.Invoke(delta)'), source.index('player.states?.Tick(delta)'))
            self.assertIn('if (Creator3) states?.Tick(Time.deltaTime);', source)


if __name__ == '__main__':
    unittest.main()
