"""The rewrite compile gate splits runtime scripts into Unity's assemblies, so missing references fail early."""
import importlib.util
import json
import shutil
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path

from grea.common import GreaError
from grea.host.provider_tools import resolve


def pinned_dotnet():
    """GREA's .NET 8 ships the netstandard2.1 targeting pack the feed-less compile gate needs."""
    try:
        return str(resolve('dotnet8', install=False))
    except GreaError:
        return None

GATE = Path(__file__).parents[2] / 'plugin/skills/grea-develop/assets/full-rewrite/compile_runtime.py'


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def definition(folder, name, guid, **data):
    write(folder / f'{name}.asmdef', json.dumps(dict(name=name, **data)))
    write(folder / f'{name}.asmdef.meta', f'fileFormatVersion: 2\nguid: {guid}\n')


class CompileGateTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / 'GreaRewrite').mkdir()
        shutil.copy2(GATE, self.root / 'GreaRewrite/compile_runtime.py')
        (self.root / 'managed').mkdir()
        write(self.root / 'GreaRewrite/compile.json', json.dumps(dict(unityManaged=str(self.root / 'managed'), dotnet=pinned_dotnet() or 'dotnet')))

    def gate(self):
        spec = importlib.util.spec_from_file_location('gate_under_test', self.root / 'GreaRewrite/compile_runtime.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def project(self, use_reference):
        assets = self.root / 'Assets'
        definition(assets / 'Core', 'Core', 'a' * 32)
        definition(assets / 'Feature', 'Feature', 'b' * 32, references=['GUID:' + 'a' * 32] if use_reference else [])
        write(assets / 'Core/Node.cs', 'namespace Core { public class Node { } }')
        write(assets / 'Feature/Flow.cs', 'namespace Feature { public class Flow { public Core.Node node; } }')

    def test_scripts_follow_definitions_references_and_constraints(self):
        assets = self.root / 'Assets'
        definition(assets / 'Core', 'Core', 'a' * 32)
        definition(assets / 'Tool', 'Tool', 'c' * 32, includePlatforms=['Editor'])
        definition(assets / 'Probe', 'Probe', 'd' * 32, defineConstraints=['UNITY_EDITOR'])
        write(assets / 'Core/Deep/Node.cs', 'class A {}')
        write(assets / 'Moved/Core.asmref', json.dumps(dict(reference='GUID:' + 'a' * 32)))
        write(assets / 'Moved/Item.cs', 'class B {}')
        write(assets / 'Loose/Game.cs', 'class C {}')
        write(assets / 'Plugins/Lib.cs', 'class D {}')
        write(assets / 'Tool/Window.cs', 'class E {}')
        write(assets / 'Probe/Probe.cs', 'class F {}')
        live, _ = self.gate().assemblies(set())
        names = {name: sorted(p.name for p in entry['sources']) for name, entry in live.items()}
        self.assertEqual(names, {'Core': ['Item.cs', 'Node.cs'], 'Assembly-CSharp': ['Game.cs'],
                                 'Assembly-CSharp-firstpass': ['Lib.cs']})
        live, _ = self.gate().assemblies({'UNITY_EDITOR'})
        self.assertIn('Probe', live)

    @unittest.skipUnless(pinned_dotnet(), 'GREA .NET 8 SDK required')
    def test_missing_assembly_reference_fails_and_the_reference_fixes_it(self):
        self.project(use_reference=False)
        result = subprocess.run([sys.executable, 'GreaRewrite/compile_runtime.py'], cwd=self.root, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('Assets/Feature/Flow.cs', result.stdout.replace('\\', '/'))
        self.assertIn('CS0246', result.stdout)
        definition(self.root / 'Assets/Feature', 'Feature', 'b' * 32, references=['Core'])
        result = subprocess.run([sys.executable, 'GreaRewrite/compile_runtime.py'], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('Build succeeded.', result.stdout)

    @unittest.skipUnless(pinned_dotnet(), 'GREA .NET 8 SDK required')
    def test_references_are_not_transitive_as_in_unity(self):
        self.project(use_reference=True)
        assets = self.root / 'Assets'
        definition(assets / 'Binding', 'Binding', 'e' * 32, references=['Feature'])
        write(assets / 'Binding/Wire.cs', 'namespace Binding { public class Wire { public Core.Node node; } }')
        result = subprocess.run([sys.executable, 'GreaRewrite/compile_runtime.py'], cwd=self.root, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('Assets/Binding/Wire.cs', result.stdout.replace('\\', '/'))

    @unittest.skipUnless(pinned_dotnet(), 'GREA .NET 8 SDK required')
    def test_single_assembly_mode_ignores_boundaries(self):
        self.project(use_reference=False)
        config = json.loads((self.root / 'GreaRewrite/compile.json').read_text())
        write(self.root / 'GreaRewrite/compile.json', json.dumps(dict(config, assemblyBoundaries=False)))
        result = subprocess.run([sys.executable, 'GreaRewrite/compile_runtime.py'], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == '__main__':
    unittest.main()
