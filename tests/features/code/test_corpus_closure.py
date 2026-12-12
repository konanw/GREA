"""Candidate-corpus declaration closure on an authored two-assembly corpus.

The declaration assemblies are compiled here from authored C#; no game input is
used. The test proves the closure mechanics, not any recovered behaviour.
"""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from grea.kernel.errors import DevelopmentError

VENDOR = '''namespace Vendor {
public enum Mode : byte { Off = 0, Fast = 2 }
public delegate int Scorer(string name, ref int total);
public interface IThing { int Value { get; } void Run(Mode mode); event System.Action Changed; }
public abstract class Base { protected Base(int seed) { } public abstract string Label { get; } }
public class Client : Base, IThing, System.IDisposable {
    public const int Limit = 7;
    public static readonly Client Shared;
    public Client(string name, int retries = 3) : base(retries) { }
    public override string Label { get { return "x"; } }
    public int Value { get { return 1; } }
    public int this[string key] { get { return 0; } set { } }
    public event System.Action Changed;
    public void Run(Mode mode) { }
    public static Client Create(int size = 3, Mode mode = Mode.Fast) { return null; }
    public T Pick<T>(System.Collections.Generic.List<T> items, out bool found) where T : class, new() { found = false; return null; }
    public static bool operator ==(Client left, Client right) { return object.ReferenceEquals(left, right); }
    public static bool operator !=(Client left, Client right) { return !object.ReferenceEquals(left, right); }
    public static Client operator +(Client left, Client right) { return left; }
    void System.IDisposable.Dispose() { }
    private int hidden;
    public class Options { public bool Verbose; }
    public abstract class Derived<T> : Base where T : struct, System.Enum {
        protected Derived(int seed) : base(seed) { }
        public abstract override string Label { get; }
    }
}
}'''
GAME_DECLARATIONS = '''namespace Game {
public class Excluded { public int Count; public Vendor.Client Owner() { return null; } internal static string Describe(Vendor.Mode mode) { return ""; } }
public struct Slot { public int Index; public Slot(int index) { Index = index; } }
public class Present { }
}'''
PRESENT = 'namespace Game { public class Present { public int Value() { return Core.Util.Twice(2); } } }\n'
USES = '''namespace Game { public class Uses {
    public int Run(Vendor.Client client) {
        var made = Vendor.Client.Create();
        made.Run(Vendor.Mode.Fast);
        var excluded = new Excluded();
        Slot slot = new Slot(3);
        Vendor.Scorer scorer = null;
        return excluded.Count + slot.Index + client["k"] + Vendor.Client.Limit + (scorer == null ? 0 : 1) + (Excluded.Describe(Vendor.Mode.Off) == null ? 0 : 1);
    }
} }
'''
UTIL = 'namespace Core { public static class Util { public static int Twice(int value) { return value * 2; } } }\n'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def toolchain():
    if not shutil.which('dotnet'):
        pytest.skip('Local .NET SDK required')
    from grea.development.csharp import _resolve_toolchain
    tools = _resolve_toolchain()
    packs = sorted((Path(tools['sdkRoot']).parents[1]/'packs/Microsoft.NETCore.App.Ref').glob('8.*/ref/net8.0'))
    if not packs:
        pytest.skip('Local .NET 8 reference pack required')
    return tools, sorted(packs[-1].glob('*.dll'))


def library(tools, references, directory, name, source, extra=()):
    directory.mkdir(parents=True, exist_ok=True)
    code = directory/(name+'.cs');code.write_text(source)
    target = directory/(name+'.dll')
    done = subprocess.run([tools['dotnet'], tools['compiler'], '-nologo', '-target:library', '-out:'+str(target),
                           *['-r:'+str(r) for r in [*references, *extra]], str(code)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout+done.stderr
    return target


def fixture(tmp_path, *, uses=USES, mutate=None):
    tools, references = toolchain()
    declared = tmp_path/'declared'
    vendor = library(tools, references, declared, 'Vendor', VENDOR)
    game = library(tools, references, declared, 'Game', GAME_DECLARATIONS, [vendor])
    corpus = tmp_path/'corpus'
    (corpus/'Game').mkdir(parents=True);(corpus/'Core').mkdir()
    (corpus/'Game/Present.cs').write_text(PRESENT);(corpus/'Game/Uses.cs').write_text(uses)
    (corpus/'Core/Util.cs').write_text(UTIL)
    spec = dict(schemaVersion=1,
                assemblies=[dict(name='Game', roots=['corpus/Game']), dict(name='Core', roots=['corpus/Core'])],
                references=[dict(path=str(p), sha256=sha(p)) for p in references],
                declarationAssemblies=[dict(path=str(vendor), sha256=sha(vendor)), dict(path=str(game), sha256=sha(game))])
    if mutate:
        mutate(spec)
    manifest = tmp_path/'request.json';manifest.write_text(json.dumps(spec))
    return manifest


def close(manifest, output):
    from grea.features.code.corpus_closure import command
    args = SimpleNamespace(command='code', action='close-candidate-corpus', manifest=str(manifest), expected_manifest=sha(manifest),
                           output=str(output), timeout_seconds=900)
    declared = command()
    return declared.handler(args, [], declared.parser).value


def run(manifest, output, *, after_tool=None):
    from grea.development.csharp import build_roslyn_tool
    from grea.recovery.code.wasm.corpus_closure import close as recovery_close, TOOL

    def run_tool(source, request):
        temp, dll, identity = build_roslyn_tool(source, TOOL)
        try:
            done = subprocess.run([identity['dotnet'], str(dll), str(request)], capture_output=True, text=True, timeout=900)
        finally:
            temp.cleanup()
        assert done.returncode == 0, done.stdout+done.stderr
        if after_tool:
            after_tool()
        return dict(sdkVersion=identity['sdkVersion'])
    return recovery_close(SimpleNamespace(manifest=str(manifest), expected_manifest=sha(manifest), output=str(output)), run_tool=run_tool)


def test_missing_declarations_close_per_assembly_with_observed_references(tmp_path):
    manifest = fixture(tmp_path)
    out = tmp_path/'closure'
    receipt = run(manifest, out)
    assert receipt['status'] == 'closed' and receipt['remainingErrors'] == 0
    assert receipt['adoptedMethods'] == 0 and receipt['native'] == 'not_run'
    report = json.loads((out/'closure-report.json').read_text())
    sources = {str(p): sha(p) for p in (tmp_path/'corpus').rglob('*.cs')}
    assert report['sourceHashes'] == sources
    digest = hashlib.sha256()
    for path, fingerprint in sorted(sources.items()):
        digest.update(path.encode() + b'\0' + fingerprint.encode() + b'\n')
    assert receipt['sources']['sha256'] == digest.hexdigest()
    declared = {(r['assembly'], r['type']): r for r in report['declarations']}
    # Declared once in their own assembly; a type the corpus already owns is never redeclared.
    assert {('Vendor', 'Vendor.Client'), ('Vendor', 'Vendor.Mode'), ('Vendor', 'Vendor.Scorer'), ('Game', 'Game.Excluded'), ('Game', 'Game.Slot')} <= set(declared)
    assert ('Game', 'Game.Present') not in declared
    assert declared[('Vendor', 'Vendor.Mode')]['kind'] == 'enum' and declared[('Vendor', 'Vendor.Scorer')]['kind'] == 'delegate'
    assert declared[('Game', 'Game.Slot')]['kind'] == 'struct' and receipt['declarations']['closureOnlyAssemblies'] == ['Vendor']
    client = (out/declared[('Vendor', 'Vendor.Client')]['path']).read_text()
    assert 'enum Mode : byte' in (out/declared[('Vendor', 'Vendor.Mode')]['path']).read_text()
    for expected in ('public const int Limit = unchecked((int)(7));', 'int retries = unchecked((int)(3))', ': base(default(int))',
                     'void global::System.IDisposable.Dispose()', 'this[string key]', 'operator +(', 'where T : class, new()',
                     'global::Vendor.Mode mode = unchecked((global::Vendor.Mode)(2))', 'public class Options', 'throw new global::System.NotSupportedException('):
        assert expected in client, expected
    assert 'abstract override string Label' in client and 'where T : struct, global::System.Enum' in client
    assert 'global::System.ValueType' not in client
    assert 'hidden' not in client
    definitions = {d['assembly']: json.loads((out/d['path']).read_text()) for d in receipt['assemblyDefinitions']}
    # Core is only used inside a method body: the declaration assembly never recorded that reference.
    assert definitions['Game']['references'] == ['Core', 'Vendor'] and definitions['Core']['references'] == []
    game = next(d for d in receipt['assemblyDefinitions'] if d['assembly'] == 'Game')
    assert game['referencesObservedInBodies'] == ['Core'] and definitions['Vendor']['autoReferenced'] is False
    assert definitions['Game']['allowUnsafeCode'] is False and receipt['deepNesting'] == []


def test_unrelated_errors_remain_reported_and_the_command_is_partial(tmp_path):
    manifest = fixture(tmp_path, uses=USES.replace('return excluded.Count', 'int wrong = "text"; Unknown.Api.Call(); return excluded.Count'))
    result = close(manifest, tmp_path/'closure')
    assert result['status'] == 'partial' and result['data']['remainingErrors'] == 2
    codes = {r['code']: r for r in result['data']['remainingByCode']}
    assert set(codes) == {'CS0029', 'CS0103'} and 'Uses.cs' in codes['CS0029']['example']
    assert result['data']['unresolvedNames'] == [dict(name='CS0103 Unknown', count=1)]
    assert result['data']['declarations']['types'] >= 5


def test_request_pins_budgets_and_provider_overlap_are_rejected_before_output(tmp_path):
    def drifted(spec):
        spec['declarationAssemblies'][0]['sha256'] = '0'*64
    def overlapping(spec):
        spec['declarationAssemblies'].append(spec['references'][0])
    def duplicate(spec):
        spec['assemblies'].append(dict(name='Game', roots=['corpus/Core']))
    for index, mutate in enumerate((drifted, overlapping, duplicate)):
        base = tmp_path/str(index);base.mkdir()
        manifest = fixture(base, mutate=mutate)
        with pytest.raises((DevelopmentError, ValueError)):
            run(manifest, base/'closure')
        assert not (base/'closure').exists()


def test_emit_diagnostic_prevents_closed_receipt(tmp_path):
    source = '''using System.Threading.Tasks;
public class AsyncWrite {
    static int number;
    static ref int Slot() { return ref number; }
    public static async Task Run() { Slot() += await Task.FromResult(1); }
}'''
    result = close(fixture(tmp_path, uses=source), tmp_path/'closure')
    assert result['status'] == 'partial'
    assert result['data']['remainingErrors'] == 1
    assert result['data']['remainingByCode'][0]['code'] == 'CS8178'


def test_changed_compiler_input_prevents_receipt(tmp_path):
    manifest = fixture(tmp_path)
    source = tmp_path/'corpus/Core/Util.cs'
    initial = sha(source)
    out = tmp_path/'closure'
    with pytest.raises(ValueError, match='Source changed during compilation'):
        run(manifest, out, after_tool=lambda: source.write_text('invalid C#'))
    assert json.loads((out/'closure-report.json').read_text())['sourceHashes'][str(source)] == initial
    assert not (out/'closure.json').exists()
    assert not (out/'AssemblyDefinitions').exists()


def test_unsafe_or_colliding_names_never_write_definitions(tmp_path):
    from grea.recovery.code.wasm.corpus_closure import assembly_definitions
    marker = tmp_path/'escape-marker.asmdef'
    marker.write_text('untouched')
    out = tmp_path/'closure'
    manifest = fixture(tmp_path)
    spec = json.loads(manifest.read_text())
    for name in ('../../escape-marker', str(tmp_path/'escape-marker'), r'..\escape-marker',
                 'C:relative', 'NUL', 'ends.', 'core'):
        spec['assemblies'][0]['name'] = name
        manifest.write_text(json.dumps(spec))
        result = close(manifest, out)
        assert result['status'] == 'failed' and 'assembly name' in result['diagnostics'][0]['message']
        assert marker.read_text() == 'untouched' and not out.exists()
        rows = [dict(name='Core', references=[]), dict(name=name, references=[])]
        with pytest.raises(ValueError):
            next(assembly_definitions(rows))
    rows = [dict(name='Sample-代码.Core', references=[])]
    assert next(assembly_definitions(rows))[1]['name'] == 'Sample-代码.Core'


def test_predefined_unity_assemblies_get_no_definition_and_mark_their_references_automatic():
    from grea.recovery.code.wasm.corpus_closure import assembly_definitions
    rows = [dict(name='Assembly-CSharp', references=['Logic'], usedTargetReferences=['UnityEngine.UI', 'UnityEngine.CoreModule', 'mscorlib', 'System.Core']),
            dict(name='Logic', references=['Base'], usedTargetReferences=['Unity.TextMeshPro', 'netstandard']),
            dict(name='Base', references=[], usedTargetReferences=[])]
    result = {name: definition for name, definition, _ in assembly_definitions(rows)}
    assert result['Assembly-CSharp'] is None
    assert result['Logic'] == dict(name='Logic', references=['Base', 'Unity.TextMeshPro'], allowUnsafeCode=True, autoReferenced=True, overrideReferences=False)
    assert result['Base']['autoReferenced'] is False and result['Base']['references'] == []


def test_global_namespace_and_stripped_comparison_peer(tmp_path):
    # Simulate a managed declaration image in which only op_Inequality retains its operator name.
    def strip_peer(spec):
        vendor = Path(spec['declarationAssemblies'][0]['path'])
        image = vendor.read_bytes()
        assert image.count(b'op_Equality\0') == 1
        vendor.write_bytes(image.replace(b'op_Equality\0', b'xx_Equality\0'))
        spec['declarationAssemblies'][0]['sha256'] = sha(vendor)

    uses = 'public class Uses { public global::Vendor.Client Make() => null; }'
    out = tmp_path / 'closure'
    receipt = run(fixture(tmp_path, uses=uses, mutate=strip_peer), out)
    assert receipt['remainingErrors'] == 0
    source = (out / 'DeclarationClosure/Vendor/Vendor.Client.cs').read_text()
    assert 'bool op_Inequality(' in source and ' operator !=(' not in source
