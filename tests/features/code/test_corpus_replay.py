import hashlib
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from features.code.test_corpus_closure import library, toolchain
from recovery.code.wasm.test_candidate_corpus import corpus_request, with_method_reviews
from grea.host.roslyn import resolve_toolchain
from grea.features.code.corpus_closure import compiler_runner
from grea.recovery.code.wasm.corpus_closure import assembly_graph, close
from grea.recovery.code.wasm.corpus_replay import check_binaries, freeze, index_methods, locked_manifest, replay


def pin(path):
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def test_portable_full_export_and_private_provider_surface(tmp_path):
    original = tmp_path/'original'
    original.mkdir()
    args = corpus_request(original)
    with_method_reviews(args, [(0, '0020002802080b', b'return null;')])
    tools, refs = toolchain()
    # The replay compiles with the product's own toolchain, which need not be the one that builds the fixtures.
    frozen = resolve_toolchain()
    compiler = {k:frozen[k] for k in ('sdkVersion','hashes')}
    api = 'class Value { public static int Read() => 41; }'
    provider = library(tools, refs, original/'sdk', 'Provider', 'namespace Vendor { internal '+api+' }')
    public = library(tools, refs, original/'old', 'Provider', 'namespace Vendor { public '+api+' }')
    game = library(tools, refs, original/'source', 'Game',
                   'namespace Example { public class Node {} public class Counter { public int Value; } }')
    engine = library(tools, refs, original/'engine', 'Engine', '''
namespace UnityEngine { public class Object {} }
namespace UnityEngine.UI { public class UIStub {} }
namespace UnityEngine.Events { public class EventStub {} }
namespace UnityEngine.EventSystems { public class EventSystem {} }''')
    review = original/'review.txt'
    review.write_text('Original API made the top-level type public. Keep the implementation of Read from the supplied target.')
    support = original/'Support.cs'
    support.write_text('class UsesProvider { public static int Run(Example.Counter counter) => Vendor.Value.Read() + counter.Value; }')
    recipe = original/'recipe.json'
    recipe.write_text(json.dumps(dict(schemaVersion=1, exportRequest=pin(Path(args.manifest)), compilation=dict(
        assemblyGraph=[dict(name='Game',projectReferences=[])], references=[pin(p) for p in [*refs, provider, engine]],
        declarationAssemblies=[pin(game)], declarationReferences=[pin(p) for p in refs],
        supportSources=[dict(assembly='Game',**pin(support))],
        providerSurfaces=[dict(assembly='Provider', original=pin(public), review=pin(review), types=['Vendor.Value'])]))))
    frozen = freeze(SimpleNamespace(manifest=recipe, expected_manifest=pin(recipe)['sha256'], output=tmp_path/'frozen'), compiler)
    source_bytes = provider.read_bytes()
    shutil.rmtree(original)
    root = tmp_path/'other folder'
    shutil.move(tmp_path/'frozen', root)
    lock = root/'replay-inputs.json'
    compilation = json.loads(lock.read_text())['compilation']
    assert json.loads((root/'export.json').read_text())['compilationDeclarations'] == dict(
        assemblies=compilation['declarationAssemblies'], references=compilation['declarationReferences'])
    first = SimpleNamespace(manifest=lock, expected_manifest=frozen['sha256'], output=tmp_path/'first', jobs=1, compare_to=None)
    assert replay(first, compiler, compiler_runner(120))['status'] == 'ok'
    receipt = json.loads((first.output/'replay.json').read_text())
    assert receipt['supersededReviewedMethods'] == 1
    assert receipt['methods']['count'] == 3 and receipt['candidateFiles'] == 1 and receipt['remainingErrors'] == 0
    assert receipt['declarations'] == 1 and receipt['initialErrors'] > 0
    overlay = (first.output/receipt['providerSurfaces'][0]['path']).read_bytes()
    assert len(overlay) == len(source_bytes) and 1 < sum(a != b for a,b in zip(overlay, source_bytes)) <= 17
    next_root = tmp_path/'second input'
    shutil.move(root, next_root)
    second = SimpleNamespace(manifest=next_root/'replay-inputs.json', expected_manifest=frozen['sha256'],
                             output=tmp_path/'second', jobs=1, compare_to=first.output/'replay.json')
    result = replay(second, compiler, compiler_runner(120))
    assert result['status'] == 'ok' and result['comparison']['comparedMethods'] == 3
    assert result['comparison']['changedMethods'] == 0 and result['comparison']['allAssemblyBinariesIdentical']
    assert result['comparison']['compilerSourcesIdentical'] and result['comparison']['providerReferencesIdentical']
    def change_before_compilation(source, request):
        inputs = json.loads(request.read_text())
        support_file = next(Path(p) for p in inputs['assemblies'][0]['sources'] if Path(p).name == support.name)
        with support_file.open('a') as stream:
            stream.write('\n// changed between export and compilation\n')
        return compiler_runner(120)(source, request)

    changed = SimpleNamespace(manifest=second.manifest, expected_manifest=frozen['sha256'],
                              output=tmp_path/'changed', jobs=1, compare_to=None)
    with pytest.raises(ValueError, match='Roslyn consumed different candidate or support sources'):
        replay(changed, compiler, change_before_compilation, run_reference_tool=compiler_runner(120))
    rows = json.loads((second.output/'replay.json').read_text())['binaries']
    (second.output/rows[0]['path']).write_bytes(b'changed')
    with pytest.raises(ValueError, match='emitted assembly'):
        check_binaries(second.output, rows)
    changed_sdk = json.loads(second.manifest.read_text())['compilation']['providerSurfaces'][0]['review']['path']
    (next_root/changed_sdk).write_text('different')
    with pytest.raises(ValueError, match='Frozen input differs'):
        locked_manifest(second.manifest, frozen['sha256'], compiler)


def test_missing_nodes_and_cycles_are_not_compiled_as_unrelated_assemblies():
    with pytest.raises(ValueError, match='absent'):
        assembly_graph([dict(name='Logic', projectReferences=['Core'])], ['Logic'])
    with pytest.raises(ValueError, match='Cyclic'):
        assembly_graph([dict(name='Logic',projectReferences=['Core']),dict(name='Core',projectReferences=['Logic'])], ['Logic'])


def test_method_identity_is_independent_of_owner_order(tmp_path):
    catalog = tmp_path/'methods.jsonl'
    output = tmp_path/'replay'
    output.mkdir()
    row = dict(typeIndex=3, assembly='Game', name='Run', token=0x06000001, category='game-business',
               status='unrestored_body', sourceBody=None, target=None)

    def index(indices):
        catalog.write_text(''.join(json.dumps(dict(row, metadataMethodIndex=i))+'\n' for i in indices))
        return index_methods(tmp_path, output, dict(selectedMethods=len(indices), catalogPins={catalog.name: pin(catalog)['sha256']}))

    assert index([9, 1])['count'] == 2
    assert [json.loads(line)['metadataMethodIndex'] for line in (output/catalog.name).read_text().splitlines()] == [1, 9]
    with pytest.raises(ValueError, match='Duplicate original method index'):
        index([9, 1, 9])


def test_review_cannot_restore_a_missing_provider_member(tmp_path):
    tools, refs = toolchain()
    original = library(tools, refs, tmp_path/'old', 'Provider', 'public class Service { public static int Value; }')
    target = library(tools, refs, tmp_path/'target', 'Provider', 'internal class Service { }')
    declared = library(tools, refs, tmp_path/'declared', 'Game', 'public class Consumer { }')
    source = tmp_path/'Use.cs'
    source.write_text('class Consumer { static int Read() => Service.Value; }')
    review = tmp_path/'review.txt'
    review.write_text('The original type was public.')
    manifest = tmp_path/'closure.json'
    manifest.write_text(json.dumps(dict(schemaVersion=1, assemblies=[dict(name='Game', roots=[str(source)])],
        references=[pin(p) for p in [*refs, target]], declarationAssemblies=[pin(declared)],
        declarationReferences=[pin(p) for p in refs], providerSurfaces=[dict(assembly='Provider',
        original=pin(original), review=pin(review), types=['Service'])])))
    args = SimpleNamespace(manifest=manifest, expected_manifest=pin(manifest)['sha256'], output=tmp_path/'closed')
    with pytest.raises(ValueError, match='Target provider lacks public members'):
        close(args, run_tool=compiler_runner(120))
    assert not (args.output/'ProviderReferences'/'Provider.dll').exists()


def test_target_sources_of_the_source_request_must_be_compiled(tmp_path):
    from recovery.code.wasm.test_candidate_corpus import with_target_source
    args = corpus_request(tmp_path, 'standard-provider')
    stand_in = with_target_source(tmp_path, args)
    other = tmp_path/'Other.cs'
    other.write_text('class Other { }')
    reference = tmp_path/'reference.dll'
    reference.write_bytes(b'reference')
    def recipe(support):
        path = tmp_path/'recipe.json'
        path.write_text(json.dumps(dict(schemaVersion=1, exportRequest=pin(Path(args.manifest)), compilation=dict(
            assemblyGraph=[dict(name='Game',projectReferences=[])], references=[pin(reference)], declarationAssemblies=[pin(reference)],
            supportSources=[dict(assembly='Game',**pin(support))]))))
        return SimpleNamespace(manifest=path, expected_manifest=pin(path)['sha256'], output=tmp_path/('frozen-'+support.stem))
    with pytest.raises(ValueError, match='must be compiled support sources'):
        freeze(recipe(other), dict(sdkVersion='test', hashes={}))
    # A referenced assembly can be declared to be built from the target sources instead.
    def declared(assembly, source_file):
        path = tmp_path/('declared-'+assembly+'.json')
        path.write_text(json.dumps(dict(schemaVersion=1, exportRequest=pin(Path(args.manifest)), compilation=dict(
            assemblyGraph=[dict(name='Game',projectReferences=[])], references=[pin(reference)], declarationAssemblies=[pin(reference)],
            supportSources=[dict(assembly='Game',**pin(other))], referenceSources=[dict(assembly=assembly,**pin(source_file))]))))
        return SimpleNamespace(manifest=path, expected_manifest=pin(path)['sha256'], output=tmp_path/('frozen-declared-'+assembly))
    with pytest.raises(ValueError, match='assigned to referenced assemblies'):
        freeze(declared('unknown', stand_in), dict(sdkVersion='test', hashes={}))
    try:
        freeze(declared('reference', stand_in), dict(sdkVersion='test', hashes={}))
    except ValueError as error:
        assert 'support sources' not in str(error) and 'referenced assemblies' not in str(error)
    try:
        freeze(recipe(stand_in), dict(sdkVersion='test', hashes={}))
    except ValueError as error:
        assert 'compiled support sources' not in str(error)
