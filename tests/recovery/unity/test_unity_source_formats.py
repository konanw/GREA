import importlib.util
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from grea.recovery.unity import unity_source_formats as formats

FIXTURE = Path(__file__).resolve().parents[2] / 'fixtures' / 'unity-6000.6' / 'fixture.bundle'
HAS_UNITYPY = importlib.util.find_spec('UnityPy') is not None
FIXTURE_OBJECTS = [('AssetBundle', 'fixture'), ('AudioClip', 'tone'), ('GameObject', 'Box'), ('GameObject', 'Lid'),
                   ('TextAsset', 'note'), ('Transform', ''), ('Transform', '')]


def unityfs(bundle_format, revision):
    return b'UnityFS\0' + bundle_format.to_bytes(4, 'big') + b'5.x.x\0' + revision.encode() + b'\0' + bytes(32)


def objects(env):
    return sorted((o.type.name, getattr(o.read(), 'm_Name', '')) for o in env.objects)


class ContainerFactsTests(unittest.TestCase):
    def test_reads_bundle_format_and_revision_from_the_plain_header(self):
        self.assertEqual(formats.container_facts(unityfs(8, '6000.6.2f1')),
                         dict(container='UnityFS', bundleFormat=8, unityRevision='6000.6.2f1'))
        self.assertEqual(formats.container_facts(b'UnityWebData1.0\0' + bytes(8)), dict(container='UnityWebData1.0'))
        self.assertEqual(formats.container_facts(bytes(48))['container'], 'serialized')

    def test_only_unity_6000_5_and_later_go_through_the_export_rewrite(self):
        self.assertFalse(formats.needs_export_compat(unityfs(8, '2021.3.30f1')))
        self.assertFalse(formats.needs_export_compat(unityfs(8, '6000.4.1f1')))
        self.assertTrue(formats.needs_export_compat(unityfs(8, '6000.6.2f1')))
        # A stripped header falls back to the versions the serialized files recorded.
        self.assertFalse(formats.needs_export_compat(unityfs(8, '0.0.0')))
        self.assertFalse(formats.needs_export_compat(b'UnityWebData1.0\0', ['2021.3.30f1']))
        self.assertTrue(formats.needs_export_compat(b'UnityWebData1.0\0', ['2021.3.30f1', '6000.6.2f1']))
        self.assertTrue(formats.needs_export_compat(unityfs(8, '0.0.0'), lambda: ['6000.6.2f1']))
        self.assertFalse(formats.needs_export_compat(unityfs(8, '2021.3.30f1'), lambda: self.fail('header decides')))


class UnsupportedSourceTests(unittest.TestCase):
    def fake(self, error):
        def load(raw):
            raise error
        return patch.dict(sys.modules, {'UnityPy': SimpleNamespace(load=load)})

    def test_newer_bundle_format_is_refused_before_reading(self):
        with self.fake(AssertionError('must not read')):
            with self.assertRaises(formats.UnsupportedUnitySource) as caught:
                formats.load(unityfs(10, '6000.9.0a1'))
        message = str(caught.exception)
        self.assertIn('Unity source version is not supported: 6000.9.0a1', message)
        self.assertIn('UnityFS format 10', message)
        self.assertEqual(caught.exception.as_dict()['code'], 'UNITY_SOURCE_VERSION_UNSUPPORTED')

    def test_type_tree_layout_errors_become_an_unsupported_version(self):
        error = struct.error('iterative unpacking requires a buffer of a multiple of 32 bytes')
        with self.fake(error):
            with self.assertRaises(formats.UnsupportedUnitySource) as caught:
                formats.load(unityfs(8, '6000.6.2f1'))
        self.assertIn('6000.6.2f1', str(caught.exception))
        self.assertIs(caught.exception.__cause__, error)

    def test_failures_on_verified_versions_keep_their_own_error(self):
        with self.fake(IndexError('list index out of range')):
            with self.assertRaises(IndexError):
                formats.load(unityfs(8, '2021.3.30f1'))

    def test_any_failure_on_an_unverified_newer_revision_is_unsupported(self):
        with self.fake(IndexError('list index out of range')):
            with self.assertRaises(formats.UnsupportedUnitySource):
                formats.load(unityfs(8, '6000.8.0f1'))

    def test_error_crosses_process_boundaries_intact(self):
        import pickle
        error = formats.UnsupportedUnitySource(dict(unityRevision='6000.9.0f1', bundleFormat=10), 'newer format')
        copy = pickle.loads(pickle.dumps(error))
        self.assertEqual((str(copy), copy.as_dict()), (str(error), error.as_dict()))

    def test_inspection_failure_is_reported_as_unsupported_version(self):
        from grea.recovery.unity.recover_unity import _unread
        unsupported = formats.UnsupportedUnitySource(dict(unityRevision='6000.9.0f1', serializedFormat=30), 'newer format')
        row = _unread(dict(status='unsupported_source', unsupported=unsupported.as_dict()), 'SourceInspection')
        self.assertEqual(row['code'], 'UNITY_SOURCE_VERSION_UNSUPPORTED')
        self.assertIn('serialized file format 30', row['message'])
        self.assertEqual(row['details']['maxSerializedFormat'], formats.MAX_SERIALIZED_FORMAT)


@unittest.skipUnless(HAS_UNITYPY, 'UnityPy is not installed')
class Unity6000FixtureTests(unittest.TestCase):
    def test_fixture_reads_with_the_pinned_reader(self):
        import UnityPy
        from grea.recovery.sources.unity_worker import PROVIDER_VERSION
        self.assertEqual(UnityPy.__version__, PROVIDER_VERSION)
        env = formats.load(FIXTURE.read_bytes())
        self.assertEqual(objects(env), FIXTURE_OBJECTS)
        self.assertEqual({f.header.version for f in env.assets}, {23})
        self.assertEqual({str(f.unity_version) for f in env.assets}, {'6000.6.2f1'})

    def test_type_trees_stored_outside_the_file_are_refused(self):
        env = formats.load(FIXTURE.read_bytes())
        env.assets[0].types[0].node = None
        with self.assertRaises(formats.UnsupportedUnitySource) as caught:
            formats.check(env, formats.container_facts(FIXTURE.read_bytes()))
        self.assertIn('outside the file', str(caught.exception))

    def test_typed_inspection_reads_every_fixture_object(self):
        from grea.recovery.sources.unity_worker import inspect_bytes
        data = inspect_bytes(FIXTURE.read_bytes())
        self.assertEqual(data['summary']['objects'], 7)
        self.assertEqual(data['summary']['unparsed'], 0)

    def test_export_input_rewrites_format_23_without_changing_objects(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            formats.export_input(FIXTURE, directory)
            receipt = __import__('json').loads((directory / 'provider-input.json').read_text())
            self.assertEqual(receipt['status'], 'derived')
            self.assertEqual(receipt['serializedFormats'], [23])
            derived = (directory / receipt['derived']).read_bytes()
            original, rewritten = formats.load(FIXTURE.read_bytes()), formats.load(derived)
            self.assertEqual({f.header.version for f in rewritten.assets}, {formats.EXPORT_SERIALIZED_FORMAT})
            self.assertEqual(formats.inventory(rewritten), formats.inventory(original))
            self.assertEqual(objects(rewritten), FIXTURE_OBJECTS)

    def test_provider_input_leaves_older_sources_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'old.bundle'
            source.write_bytes(unityfs(8, '2021.3.30f1'))
            path, receipt = formats.provider_input(source, sys.executable, Path(tmp) / 'ProviderInput-0', 60)
            self.assertEqual((path, receipt), (source, None))
            self.assertFalse((Path(tmp) / 'ProviderInput-0').exists())

    def test_provider_input_runs_the_rewrite_in_the_provider_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, receipt = formats.provider_input(FIXTURE, sys.executable, Path(tmp) / 'ProviderInput-0', 120)
            self.assertEqual(receipt['status'], 'derived')
            self.assertEqual(path, Path(tmp) / 'ProviderInput-0' / 'input' / FIXTURE.name)


if __name__ == '__main__':
    unittest.main()
