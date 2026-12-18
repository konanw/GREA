import shutil
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from grea.development.rewrite import diagnostics


def _csproj(name, files, projects=()):
    items = ''.join(f'<Compile Include="{f}" />' for f in files)
    refs = ''.join(f'<ProjectReference Include="../{p}/{p}.csproj" />' for p in projects)
    return (f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>netstandard2.1</TargetFramework>'
            f'<LangVersion>9.0</LangVersion><DefineConstants></DefineConstants></PropertyGroup>'
            f'<ItemGroup>{items}{refs}</ItemGroup></Project>')


class ReceiptTests(unittest.TestCase):
    def test_errors_in_scope_exit_as_an_error(self):
        from grea.development.result import development_result
        args = Namespace(command='code', action='rewrite-diagnostics')
        for status, code in (('errors', 2), ('ok', 0), ('partial', 1), ('not_checked', 3)):
            receipt, exit_code = development_result(args, operation=lambda a: dict(status=status))
            self.assertEqual((exit_code, receipt['data']['status']), (code, status))


@unittest.skipUnless(shutil.which('dotnet'), '.NET SDK required')
class DiagnosticsTests(unittest.TestCase):
    def test_each_assembly_reports_its_own_errors_past_a_broken_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            core = root / 'Assets/Core/Core.cs'
            core.parent.mkdir(parents=True)
            core.write_text('namespace C { public class Clock { public int Now => Missing.Value; } }\n', encoding='utf-8')
            app = root / 'Assets/App/Feature/App.cs'
            app.parent.mkdir(parents=True)
            app.write_text('namespace A { class Use { int a = new C.Clock().Now; string b = 1; Gone g; } }\n',
                           encoding='utf-8')
            other = root / 'Assets/App/Other/Other.cs'
            other.parent.mkdir(parents=True)
            other.write_text('namespace A { class Fine { } }\n', encoding='utf-8')
            for name, sources, refs in (('Core', [core], ()), ('App', [app, other], ('Core',))):
                folder = root / 'GreaRewrite/.build' / name
                folder.mkdir(parents=True)
                (folder / f'{name}.csproj').write_text(_csproj(name, sources, refs), encoding='utf-8')
            result = diagnostics.collect(root, refresh=False, depth=3)
            self.assertEqual(result['errors'], 3)
            self.assertEqual({a['name']: a['errors'] for a in result['assemblies']}, {'App': 2, 'Core': 1})
            self.assertEqual(result['status'], 'errors')
            self.assertEqual(result['folders'], [dict(folder='Assets/App/Feature', errors=2),
                                                 dict(folder='Assets/Core/Core.cs', errors=1)])
            scoped = diagnostics.collect(root, scopes=['Assets/App/Other'], refresh=False)
            self.assertEqual((scoped['status'], scoped['scopeErrors']), ('ok', 0))
            feature = diagnostics.collect(root, scopes=['Assets/App/Feature/'], refresh=False)
            self.assertEqual((feature['status'], feature['scopeErrors']), ('errors', 2))

    def test_nothing_compiled_or_a_scope_without_files_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            folder = root / 'GreaRewrite/.build/Empty'
            folder.mkdir(parents=True)
            (folder / 'Empty.csproj').write_text(_csproj('Empty', []), encoding='utf-8')
            empty = diagnostics.collect(root, refresh=False)
            self.assertEqual((empty['status'], empty['files']), ('not_checked', 0))
            source = root / 'Assets/App/App.cs'
            source.parent.mkdir(parents=True)
            source.write_text('namespace A { class Fine { } }\n', encoding='utf-8')
            folder = root / 'GreaRewrite/.build/App'
            folder.mkdir(parents=True)
            (folder / 'App.csproj').write_text(_csproj('App', [source]), encoding='utf-8')
            self.assertEqual(diagnostics.collect(root, refresh=False)['status'], 'ok')
            typo = diagnostics.collect(root, scopes=['Assets/Typo'], refresh=False)
            self.assertEqual((typo['status'], typo['scopesWithoutFiles']), ('not_checked', ['Assets/Typo']))
            some = diagnostics.collect(root, scopes=['Assets/App', 'Assets/Typo'], refresh=False)
            self.assertEqual((some['status'], some['scopesWithoutFiles']), ('partial', ['Assets/Typo']))


STUB_GATE = '''import pathlib
root = pathlib.Path(__file__).resolve().parent.parent
def proj(name, files, refs=()):
    items = "".join('<Compile Include="%s" />' % (root / f) for f in files)
    links = "".join('<ProjectReference Include="../%s/%s.csproj" />' % (r, r) for r in refs)
    folder = root / "GreaRewrite/.build" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (name + ".csproj")).write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>netstandard2.1</TargetFramework><LangVersion>9.0</LangVersion><DefineConstants></DefineConstants></PropertyGroup><ItemGroup>%s%s</ItemGroup></Project>' % (items, links))
proj("Core", ["Assets/Core/Core.cs"])
proj("App", ["Assets/App/Feature/App.cs", "Assets/App/Other/Other.cs", "Assets/App/Third/Third.cs"], ["Core"])
print("Build failed: stub")
'''


@unittest.skipUnless(shutil.which('dotnet') and shutil.which('git'), '.NET SDK and git required')
class ScopedGateTests(unittest.TestCase):
    def test_scope_must_be_clean_and_nothing_outside_may_get_worse(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / 'work'
            files = {'Assets/Core/Core.cs': 'namespace C { public class Clock { public int Now => 1; } }\n',
                     'Assets/App/Feature/App.cs': 'namespace A { class Use { Gone g; } }\n',
                     'Assets/App/Other/Other.cs': 'namespace A { class Fine { Lost l; } }\n',
                     'Assets/App/Third/Third.cs': 'namespace A { class Third { Lost l; } }\n',
                     'GreaRewrite/compile_runtime.py': STUB_GATE,
                     '.gitignore': 'GreaRewrite/.build/\n'}
            for rel, text in files.items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding='utf-8')
            git = lambda *a: subprocess.run(['git', '-C', str(root), *a], check=True, capture_output=True)
            git('init', '-q')
            git('-c', 'user.name=t', '-c', 'user.email=t@t', 'add', '-A')
            git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'base')
            cache = Path(tmp) / 'cache'
            scope = ['Assets/App/Feature/']
            metrics, failures = diagnostics.regressions(root, scope, cache)
            self.assertEqual((metrics['baseErrors'], metrics['scopeErrors']), (3, 1))
            self.assertEqual(len(failures), 1)
            self.assertIn('范围内仍有 1 个编译错误', failures[0])
            # Fixing the scope by breaking the shared core is caught outside the scope.
            (root / 'Assets/App/Feature/App.cs').write_text('namespace A { class Use { int n = new C.Clock().Now; } }\n')
            (root / 'Assets/Core/Core.cs').write_text('namespace C { public class Clock { public int Now => Missing; } }\n')
            metrics, failures = diagnostics.regressions(root, scope, cache)
            self.assertEqual(metrics['scopeErrors'], 0)
            self.assertEqual(len(failures), 2)  # a clean file broke, and the outside total grew
            self.assertIn('Assets/Core/Core.cs 0→1', failures[0])
            (root / 'Assets/Core/Core.cs').write_text(files['Assets/Core/Core.cs'])
            metrics, failures = diagnostics.regressions(root, scope, cache)
            self.assertEqual((failures, metrics['errors']), ([], 2))
            # A file that already had errors may change while the outside total does not grow...
            (root / 'Assets/App/Other/Other.cs').write_text('namespace A { class Fine { Lost l; Gone g; } }\n')
            (root / 'Assets/App/Third/Third.cs').write_text('namespace A { class Third { } }\n')
            metrics, failures = diagnostics.regressions(root, scope, cache)
            self.assertEqual(failures, [])
            self.assertEqual(metrics['shiftedOutside'], ['Assets/App/Other/Other.cs 1→2'])
            # ...but not past the base total (the scope's own errors do not count outside).
            (root / 'Assets/App/Third/Third.cs').write_text(files['Assets/App/Third/Third.cs'])
            metrics, failures = diagnostics.regressions(root, scope, cache)
            self.assertEqual(len(failures), 1)
            self.assertIn('合计从 2 增至 3', failures[0])
            # The baseline was computed once, from a detached worktree that is gone again.
            self.assertEqual(len(list(cache.glob('*.full.json'))), 1)
            self.assertFalse(list(cache.glob('tree-*')))


if __name__ == '__main__':
    unittest.main()
