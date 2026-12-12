import shutil
import tempfile
import unittest
from pathlib import Path

from grea.development.rewrite import lifecycle

ENGINE = '''namespace UnityEngine
{
    public class Object { }
    public class Component : Object { }
    public class Behaviour : Component { }
    public class MonoBehaviour : Behaviour { }
    public static class Time { public static float deltaTime; }
}
'''
GAME = '''namespace G
{
    public class BaseComp : UnityEngine.MonoBehaviour
    {
        public virtual void onLoad() { }
        public void update(double dt)
        {
            Tick(dt);
        }
        public void lateUpdate(double unused) { }
        void Tick(double d) { }
    }
    public class Comp : BaseComp
    {
        public override void onLoad() { base.onLoad(); }
        public void start() => update(0.5);
        public System.Threading.Tasks.Task onEnable() => null;
        public void onDisable() => Step(0.25);
        void Step(double seconds) { }
    }
    public class Arrow : UnityEngine.MonoBehaviour
    {
        public void update(float dt) => Move(dt);
        void Move(float d) { }
    }
    public class Clash : UnityEngine.MonoBehaviour
    {
        public void onDestroy() { }
        void OnDestroy() { }
    }
    public class Plain
    {
        public void update(double dt) { }
        public void Run() { update(1); }
    }
}
'''
WIRING = '''namespace W
{
    public static class Forwards
    {
        public static void Call(G.Comp c, G.Plain p)
        {
            c.onLoad();
            c.update(2);
            c?.start();
            p.update(3);
        }
    }
}
'''


def _csproj(name, files, projects=()):
    items = ''.join(f'<Compile Include="{f}" />' for f in files)
    refs = ''.join(f'<ProjectReference Include="../{p}/{p}.csproj" />' for p in projects)
    return (f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><LangVersion>9.0</LangVersion>'
            f'<DefineConstants></DefineConstants><AssemblyName>{name}</AssemblyName></PropertyGroup>'
            f'<ItemGroup>{items}{refs}</ItemGroup></Project>')


@unittest.skipUnless(shutil.which('dotnet'), '.NET SDK required')
class LifecycleRenameTests(unittest.TestCase):
    def workspace(self, root):
        root = Path(root).resolve()
        sources = {'Engine': ('Engine/Engine.cs', ENGINE, ()), 'Game': ('Assets/Game/Comp.cs', GAME, ('Engine',)),
                   'Wiring': ('Assets/Wiring/Forwards.cs', WIRING, ('Engine', 'Game'))}
        for name, (rel, text, deps) in sources.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
            build = root / 'GreaRewrite/.build' / name
            build.mkdir(parents=True)
            (build / f'{name}.csproj').write_text(_csproj(name, [path], deps), encoding='utf-8')
        return root

    def test_renames_hooks_call_sites_and_reports_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.workspace(tmp)
            result = lifecycle.analyse(root, ['Assets/Game/'])
            self.assertEqual(result['compileErrors'], {})
            status = {(g['source'], tuple(sorted(m['type'] for m in g['members']))): (g['status'], g['reasons'])
                      for g in result['groups']}
            self.assertEqual(status[('onLoad', ('G.BaseComp', 'G.Comp'))][0], 'ok')
            self.assertEqual(status[('onEnable', ('G.Comp',))][0], 'skipped')
            self.assertTrue(status[('onEnable', ('G.Comp',))][1][0].startswith('returns-value'))
            self.assertTrue(status[('onDestroy', ('G.Clash',))][1][0].startswith('conflict'))
            self.assertNotIn(('update', ('G.Plain',)), status)
            lifecycle.apply_edits(result['edits'])
            game = (root / 'Assets/Game/Comp.cs').read_text(encoding='utf-8')
            self.assertIn('public virtual void Awake() { }', game)
            self.assertIn('public override void Awake() { base.Awake(); }', game)
            self.assertIn('public void Update()\n        {\n            double dt = UnityEngine.Time.deltaTime;\n'
                          '            Tick(dt);', game)
            self.assertIn('public void LateUpdate() { }', game)
            self.assertIn('public void Start() => Update();', game)
            self.assertIn('public void OnDisable() => Step(0.25);', game)
            self.assertIn('public void Update() { float dt = UnityEngine.Time.deltaTime; Move(dt); }', game)
            self.assertIn('public void onDestroy() { }', game)
            self.assertIn('public System.Threading.Tasks.Task onEnable() => null;', game)
            self.assertIn('public void update(double dt) { }\n        public void Run() { update(1); }', game)
            wiring = (root / 'Assets/Wiring/Forwards.cs').read_text(encoding='utf-8')
            self.assertIn('c.Awake();\n            c.Update();\n            c?.Start();\n            p.update(3);', wiring)
            dropped = sorted(c['text'] for c in result['callSites'] if c['kind'] == 'argument-dropped')
            self.assertEqual(dropped, ['c.update(2)', 'update(0.5)'])
            again = lifecycle.analyse(root, ['Assets/Game/'])
            self.assertEqual(again['compileErrors'], {})
            self.assertEqual([g['source'] for g in again['groups'] if g['status'] == 'ok'], [])

    def test_declarations_outside_the_included_folders_stay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.workspace(tmp)
            result = lifecycle.analyse(root, ['Assets/Elsewhere/'])
            self.assertTrue(all(g['status'] == 'skipped' for g in result['groups']))
            self.assertEqual(result['edits'], [])


if __name__ == '__main__':
    unittest.main()
