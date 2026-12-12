import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from grea.development.rewrite import forwarder

CORE = '''using System;
using System.Collections.Generic;
namespace G.Core
{
    public interface IClock { double Now { get; } event Action<double> Ticked; }
    public interface INames
    {
        string this[int index] { get; set; }
        string Label { get; set; }
        string Fallback => throw new NotSupportedException();
        T Pick<T>(IList<T> items, int @event) where T : class;
        bool TryRead(string key, out int value);
        void Bump(ref int counter, params string[] tags);
        void Clear() { throw new NotSupportedException(); }
    }
    internal interface IHost : IClock, INames { }
    public static class Services
    {
        static readonly Dictionary<Type, object> map = new Dictionary<Type, object>();
        public static void Use<T>(T value) => map[typeof(T)] = value;
        public static T Get<T>() => (T)map[typeof(T)];
    }
}
'''

PROGRAM = '''using System;
using System.Collections.Generic;
using G.Core;
namespace G.Boot
{
    sealed class Clock : IClock
    {
        public double Now => 42;
        public event Action<double> Ticked;
        public void Fire() => Ticked?.Invoke(1.5);
    }
    sealed class Names : INames
    {
        readonly string[] slots = new string[3];
        public string this[int index] { get => slots[index]; set => slots[index] = value; }
        public string Label { get; set; } = "L";
        public string Fallback => "real";
        public T Pick<T>(IList<T> items, int @event) where T : class => items[@event];
        public bool TryRead(string key, out int value) { value = key.Length; return true; }
        public void Bump(ref int counter, params string[] tags) => counter += tags.Length;
        public void Clear() => Cleared = true;
        public bool Cleared;
    }
    static class Program
    {
        static int Main()
        {
            IHost host = new Forwarder();
            var clock = new Clock();
            var names = new Names();
            Services.Use<IClock>(clock);
            Services.Use<INames>(names);
            double seen = 0;
            host.Ticked += v => seen = v;
            clock.Fire();
            host[1] = "x";
            host.Label = "M";
            int counter = 1;
            host.Bump(ref counter, "a", "b");
            host.Clear();
            bool ok = host.Now == 42 && seen == 1.5 && names[1] == "x" && host[1] == "x" && names.Label == "M"
                && host.Fallback == "real" && host.Pick(new List<string> { "p", "q" }, 1) == "q"
                && host.TryRead("abcd", out int read) && read == 4 && counter == 3 && names.Cleared;
            Console.WriteLine(ok ? "forwarded" : "mismatch");
            return ok ? 0 : 1;
        }
    }
}
'''


def _csproj(name, files, projects=(), exe=False):
    items = ''.join(f'<Compile Include="{f}" />' for f in files)
    refs = ''.join(f'<ProjectReference Include="../{p}/{p}.csproj" />' for p in projects)
    kind = '<OutputType>Exe</OutputType>' if exe else ''
    return (f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>{kind}<TargetFramework>net8.0</TargetFramework>'
            f'<LangVersion>9.0</LangVersion><EnableDefaultCompileItems>false</EnableDefaultCompileItems>'
            f'<DefineConstants></DefineConstants><AssemblyName>{name}</AssemblyName></PropertyGroup>'
            f'<ItemGroup>{items}{refs}</ItemGroup></Project>')


@unittest.skipUnless(shutil.which('dotnet'), '.NET SDK required')
class ForwarderTests(unittest.TestCase):
    def test_forwards_every_member_to_the_instance_resolved_per_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            core = root / 'Assets/Core/Core.cs'
            core.parent.mkdir(parents=True)
            core.write_text(CORE.replace('namespace G.Core\n{', '[assembly: System.Runtime.CompilerServices.InternalsVisibleTo("Boot")]\nnamespace G.Core\n{'),
                            encoding='utf-8')
            build = root / 'GreaRewrite/.build/Core'
            build.mkdir(parents=True)
            (build / 'Core.csproj').write_text(_csproj('Core', [core]), encoding='utf-8')
            result = forwarder.generate(root, 'G.Core.IHost', 'global::G.Core.Services.Get<{0}>()', 'G.Boot.Forwarder',
                                        'Assets/Boot/Forwarder.cs')
            self.assertEqual((result['interfaces'], result['members'], result['skipped']), (3, 9, []))
            text = (root / 'Assets/Boot/Forwarder.cs').read_text(encoding='utf-8')
            self.assertIn('internal sealed class Forwarder : global::G.Core.IHost', text)
            self.assertIn('string global::G.Core.INames.Fallback { get => global::G.Core.Services.Get<global::G.Core.INames>().Fallback; }', text)
            program = root / 'Assets/Boot/Program.cs'
            program.write_text(PROGRAM, encoding='utf-8')
            boot = root / 'Boot'
            boot.mkdir()
            (boot / 'Boot.csproj').write_text(_csproj('Boot', [program, root / 'Assets/Boot/Forwarder.cs'], exe=True)
                                              .replace('</ItemGroup>', f'<ProjectReference Include="{build / "Core.csproj"}" /></ItemGroup>'),
                                              encoding='utf-8')
            run = subprocess.run(['dotnet', 'run', '--project', str(boot / 'Boot.csproj')], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout[-3000:] + run.stderr[-2000:])
            self.assertIn('forwarded', run.stdout)
            again = forwarder.generate(root, 'G.Core.IHost', 'global::G.Core.Services.Get<{0}>()', 'G.Boot.Forwarder',
                                       'Assets/Boot/Forwarder.cs')
            self.assertFalse(again['changed'])


if __name__ == '__main__':
    unittest.main()
