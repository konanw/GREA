import json
import os
from pathlib import Path
import tempfile
import unittest

from grea.kernel.errors import DevelopmentError
from grea.development.references import inspect_graph


def _meta(guid):
    return f"fileFormatVersion: 2\nguid: {guid}\n"


class ReferenceGraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / "project"
        self.assets = self.project / "Assets"
        self.assets.mkdir(parents=True)

    def test_guid_dependencies_reverse_edges_and_json_strings(self):
        (self.assets / "A.prefab").write_text("%YAML 1.1\n--- !u!1 &1\nobject: {fileID: 1, guid: " + "b" * 32 + "}\n")
        (self.assets / "A.prefab.meta").write_text(_meta("a" * 32))
        (self.assets / "B.asset").write_text("%YAML 1.1\n--- !u!114 &1\nobject: {fileID: 1, guid: " + "c" * 32 + "}\n")
        (self.assets / "B.asset.meta").write_text(_meta("b" * 32))
        (self.assets / "C.asset.meta").write_text(_meta("c" * 32))
        (self.assets / "config.json").write_text('{"icon":"Assets/A","display":"hello"}')
        result = inspect_graph(self.project, self.root / "out")
        self.assertEqual(result["schema"], "grea-development-reference-graph/2")
        self.assertEqual(result["guidToPath"]["a" * 32], "Assets/A.prefab")
        self.assertEqual(result["dependencies"]["Assets/A.prefab"], ["Assets/B.asset"])
        self.assertEqual(result["dependencies"]["Assets/B.asset"], ["Assets/C.asset"])
        self.assertEqual(result["reverseDependencies"]["Assets/B.asset"], ["Assets/A.prefab"])
        self.assertEqual(result["reverseDependencies"]["Assets/C.asset"], ["Assets/B.asset"])
        self.assertTrue(all(row["status"] == "unresolved" for row in result["unresolvedJsonStrings"]))
        saved = json.loads(Path(result["report"]).read_text())
        self.assertEqual(saved["schema"], "grea-development-reference-graph/2")

    def test_csharp_lexer_reports_only_exact_literal_arguments(self):
        code = ('// Resources.Load("comment");\n'
                'var text = "Resources.Load<Texture2D>(\\"string\\")";\n'
                'var exact = Resources.Load<Texture2D>("Icons/Map", typeof(Texture2D));\n'
                'var concat = Resources.Load("Icons/" + suffix);\n'
                'var verbatim = Resources.Load(@"Icons/Map");\n'
                'var interpolated = Addressables.LoadAssetAsync<Sprite>($"Icons/{name}");\n')
        (self.assets / "Loader.cs").write_text(code)
        report = inspect_graph(self.project, self.root / "out")
        self.assertEqual(len(report["literalLoads"]), 1)
        literal = report["literalLoads"][0]
        self.assertEqual(literal["key"], "Icons/Map")
        self.assertEqual(literal["type"], "Resources.Load")
        self.assertEqual(code[literal["span"][0]:literal["span"][1]], '"Icons/Map"')
        unknown_keys = [row["key"] for row in report["unknownDynamicLoads"]]
        self.assertEqual(unknown_keys, ['"Icons/" + suffix', '@"Icons/Map"', '$"Icons/{name}"'])

    def test_cache_hits_stat_identity_and_invalidation(self):
        source = self.assets / "Thing.prefab"
        source.write_text("%YAML 1.1\n--- !u!1 &1\nobject: {fileID: 1}\n")
        cache = self.root / "cache.json"
        first = inspect_graph(self.project, self.root / "first", cache)
        second = inspect_graph(self.project, self.root / "second", cache)
        self.assertEqual(first["counts"]["parse"], 1)
        self.assertEqual(second["counts"]["cacheHit"], 1)
        cache_doc = json.loads(cache.read_text())
        self.assertEqual(cache_doc["implementation"], "reference-graph/3")
        self.assertIn("ctimeNs", cache_doc["entries"]["Assets/Thing.prefab"]["stat"])
        self.assertIn("inode", cache_doc["entries"]["Assets/Thing.prefab"]["stat"])
        original_stat = source.stat()
        source.write_text("%YAML 1.1\n--- !u!1 &1\nobject: {fileID: 1, guid: " + "d" * 32 + "}\n")
        os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        third = inspect_graph(self.project, self.root / "third", cache)
        self.assertEqual(third["counts"]["parse"], 1)
        cache_doc = json.loads(cache.read_text())
        cache_doc["implementation"] = "reference-graph/old"
        cache.write_text(json.dumps(cache_doc))
        fourth = inspect_graph(self.project, self.root / "fourth", cache)
        self.assertEqual(fourth["counts"]["parse"], 1)

    def test_duplicate_guid_blocks_and_does_not_choose_arbitrary_path(self):
        (self.assets / "A.asset.meta").write_text(_meta("a" * 32))
        (self.assets / "B.asset.meta").write_text(_meta("a" * 32))
        (self.assets / "Ref.prefab").write_text("%YAML 1.1\n--- !u!1 &1\nobject: {fileID: 1, guid: " + "a" * 32 + "}\n")
        result = inspect_graph(self.project, self.root / "out")
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("a" * 32, result["guidToPath"])
        self.assertEqual(result["duplicateGuids"]["a" * 32], ["Assets/A.asset", "Assets/B.asset"])
        self.assertEqual(result["dependencies"]["Assets/Ref.prefab"], ["ambiguous:" + "a" * 32])

    def test_output_is_create_only_cache_is_distinct_and_source_is_safe(self):
        output = self.root / "out"
        inspect_graph(self.project, output)
        with self.assertRaisesRegex(DevelopmentError, "OUTPUT_EXISTS"):
            inspect_graph(self.project, output)
        shared = self.root / "shared.json"
        with self.assertRaisesRegex(DevelopmentError, "OUTPUT_OVERLAP"):
            inspect_graph(self.project, shared, shared)
        with self.assertRaisesRegex(DevelopmentError, "OUTPUT_OVERLAP"):
            inspect_graph(self.project, self.project / "report.json")
        outside = self.root / "outside"
        outside.mkdir()
        (self.assets / "link").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(DevelopmentError, "SYMLINK_PATH"):
            inspect_graph(self.project, self.root / "symlink-out")

    def test_large_binary_contributes_to_inventory_but_is_never_read(self):
        large = self.assets / "large.bundle"
        with large.open("wb") as stream:
            stream.truncate(2 * 1024 * 1024 * 1024 + 1)
        result = inspect_graph(self.project, self.root / "out")
        self.assertEqual(result["counts"]["sourceBytes"], 2 * 1024 * 1024 * 1024 + 1)
        self.assertEqual(result["counts"]["skippedBinary"], 1)
        self.assertEqual(result["counts"]["hash"], 0)

    def test_aggregate_text_read_budget_blocks_before_unbounded_parsing(self):
        from unittest.mock import patch
        (self.assets/'large.json').write_text('{"x":"0123456789"}')
        with patch('grea.development.references.MAX_TOTAL_BYTES',4):
            with self.assertRaisesRegex(DevelopmentError,'REFERENCE_TEXT_BUDGET'):
                inspect_graph(self.project,self.root/'bounded')

    def test_unresolved_guids_are_classified_as_builtin_package_or_missing(self):
        builtin, packaged, absent = "0000000000000000f000000000000000", "a"*32, "b"*32
        (self.assets/'Uses.mat').write_text("%%YAML 1.1\n--- !u!21 &2100000\nm_Shader: {fileID: 46, guid: %s, type: 0}\nm_Texture: {fileID: 2800000, guid: %s, type: 3}\n" % (builtin, packaged))
        (self.assets/'Uses.mat.meta').write_text("fileFormatVersion: 2\nguid: %s\n" % ("c"*32))
        package = self.project/'Library/PackageCache/com.vendor.kit@1234abcd/Runtime'
        package.mkdir(parents=True)
        packages = self.project/'Packages'
        packages.mkdir()
        (packages/'manifest.json').write_text(json.dumps({'dependencies': {'com.vendor.root': '2.0.0'}}))
        lock = {'dependencies': {
            'com.vendor.root': {'version': '2.0.0', 'source': 'registry', 'dependencies': {'com.vendor.kit': '1.0.0'}},
            'com.vendor.kit': {'version': '1.0.0', 'source': 'registry', 'dependencies': {}}}}
        (packages/'packages-lock.json').write_text(json.dumps(lock))
        (package.parent/'package.json').write_text('{"name":"com.vendor.kit","version":"1.0.0"}')
        (package/'Kit.png').touch()
        (package/'Kit.png.meta').write_text("fileFormatVersion: 2\nguid: %s\n" % packaged)
        # Everything referenced is provided: built-in library and an installed package.
        closed = inspect_graph(self.project, self.root/'closed')
        self.assertEqual(closed['unresolvedGuids']['builtin'], dict(guids=1, references=1))
        self.assertEqual(closed['unresolvedGuids']['packages'], dict(guids=1, references=1, byPackage={'com.vendor.kit': 1}))
        self.assertEqual(closed['unresolvedGuids']['missing']['guids'], 0)
        self.assertEqual(closed['status'], 'ok')
        (self.assets/'Broken.prefab').write_text("%%YAML 1.1\n--- !u!1 &1\nm_Sprite: {fileID: 21300000, guid: %s, type: 3}\n" % absent)
        (self.assets/'Broken.prefab.meta').write_text("fileFormatVersion: 2\nguid: %s\n" % ("d"*32))
        broken = inspect_graph(self.project, self.root/'broken')
        self.assertEqual(broken['status'], 'partial')
        self.assertEqual(broken['unresolvedGuids']['missing'], dict(guids=1, references=1,
            examples=[dict(guid=absent, references=1, firstSource='Assets/Broken.prefab')]))

        # Two versions can be present after upgrading. Only the locked version provides assets.
        old = package.parent.with_name('com.vendor.kit@stale')
        old.mkdir()
        (old/'package.json').write_text('{"name":"com.vendor.kit","version":"0.9.0"}')
        (old/'Old.png').touch()
        (old/'Old.png.meta').write_text(_meta(absent))
        stale = inspect_graph(self.project, self.root/'stale')
        self.assertEqual(stale['unresolvedGuids'], broken['unresolvedGuids'])

        # Two copies of the same version require evidence of the directory Unity selected.
        (old/'package.json').write_text((package.parent/'package.json').read_text())
        ambiguous = inspect_graph(self.project, self.root/'ambiguous')
        self.assertEqual(ambiguous['unresolvedGuids']['packages']['guids'], 0)
        resolution = self.project/'Library/PackageManager/projectResolution.json'
        resolution.parent.mkdir()
        resolution.write_text(json.dumps({'outputs': {'com.vendor.kit@1.0.0': {
            'name': 'com.vendor.kit', 'version': '1.0.0', 'source': 'registry', 'resolvedPath': str(package.parent)}}}))
        resolved = inspect_graph(self.project, self.root/'resolved')
        self.assertEqual(resolved['unresolvedGuids'], broken['unresolvedGuids'])

        # Removing the root dependency invalidates even a leftover lock or Editor resolution.
        (packages/'manifest.json').write_text('{"dependencies":{}}')
        for label in ('leftover-lock', 'empty-lock', 'no-lock'):
            if label == 'empty-lock':
                (packages/'packages-lock.json').write_text('{"dependencies":{}}')
            if label == 'no-lock':
                (packages/'packages-lock.json').unlink()
            removed = inspect_graph(self.project, self.root/label)
            self.assertEqual(removed['status'], 'partial')
            self.assertEqual(removed['unresolvedGuids']['packages']['guids'], 0)
            self.assertEqual(removed['unresolvedGuids']['missing']['guids'], 2)

    def test_explicit_text_budget_lifts_the_default_and_rejects_values_outside_its_range(self):
        from unittest.mock import patch
        (self.assets/'large.json').write_text('{"x":"0123456789"}')
        with patch('grea.development.references.MAX_TOTAL_BYTES',4):
            # The default budget would block this project; an explicit one reads it.
            result = inspect_graph(self.project,self.root/'explicit',text_budget_gib=1)
        self.assertGreater(result['counts']['textReadBytes'],4)
        for invalid in (0,65,True,'2'):
            with self.assertRaisesRegex(DevelopmentError,'REFERENCE_TEXT_BUDGET'):
                inspect_graph(self.project,self.root/('invalid-'+str(invalid)),text_budget_gib=invalid)

    def test_git_package_needs_evidence_of_the_locked_revision(self):
        name, revision, guid = 'com.vendor.plugin', '1' * 40, 'a' * 32
        url = 'https://example.org/plugin.git#' + revision
        packages = self.project/'Packages'
        packages.mkdir()
        (packages/'manifest.json').write_text(json.dumps({'dependencies': {name: url}}))
        (packages/'packages-lock.json').write_text(json.dumps({'dependencies': {
            name: {'source': 'git', 'version': url, 'hash': revision}}}))
        package = self.project/'Library/PackageCache'/(name + '@1234abcd')
        package.mkdir(parents=True)
        (package/'package.json').write_text(json.dumps({'name': name, 'version': '1.0.0'}))
        (package/'Icon.png').touch()
        (package/'Icon.png.meta').write_text(_meta(guid))
        (self.assets/'Use.mat').write_text('%YAML 1.1\nm_Texture: {fileID: 1, guid: ' + guid + '}\n')
        self.assertEqual(inspect_graph(self.project, self.root/'unknown')['status'], 'partial')
        resolution = self.project/'Library/PackageManager/projectResolution.json'
        resolution.parent.mkdir()
        resolution.write_text(json.dumps({'outputs': {name + '@' + url: {
            'name': name, 'version': '1.0.0', 'source': 'git', 'resolvedPath': str(package)}}}))
        self.assertEqual(inspect_graph(self.project, self.root/'locked')['status'], 'ok')


if __name__ == "__main__":
    unittest.main()
