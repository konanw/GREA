"""Tuanjie AssetBundle prefix stripping: self-made-sample checks.

A Tuanjie ``.ab`` is a standard UnityFS container with a random 0..63-byte prefix in front of it; removing
the prefix gives back the exact standard UnityFS bytes. Every sample here is built from code or from the
committed standard-UnityFS fixture (a self-made reference bundle), with such prefixes prepended; no real
game data is used.
"""
import contextlib
import importlib.util
import io
import json
import random
import struct
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.commands.interface import route
from grea.contracts.tuanjie import REPORT_DOCUMENT
from grea.recovery.unity import unity_source_formats as formats
from grea.recovery.unity import unity_tuanjie as tuanjie

FIXTURE = Path(__file__).resolve().parents[2] / 'fixtures' / 'unity-6000.6' / 'fixture.bundle'
HAS_UNITYPY = importlib.util.find_spec('UnityPy') is not None


def synthetic(revision, payload):
    """A minimal, size-consistent UnityFS 8 container: signature, format, generation and engine revision
    strings, the big-endian container size, then an opaque payload. Enough to exercise the header parser."""
    head = tuanjie.SIGNATURE + struct.pack('>I', 8) + b'5.x.x\0' + revision.encode() + b'\0'
    size = len(head) + 8 + len(payload)
    return head + struct.pack('>q', size) + payload


class StripTests(unittest.TestCase):
    def setUp(self):
        self.bundle = FIXTURE.read_bytes()
        self.assertEqual(self.bundle[:8], tuanjie.SIGNATURE)

    def test_every_prefix_length_round_trips_to_the_exact_bytes(self):
        rnd = random.Random(1234)
        for k in range(0, 64):
            prefix = bytes(rnd.randrange(256) for _ in range(k))
            blob = prefix + self.bundle
            self.assertEqual(tuanjie.prefix_length(blob), k)
            self.assertEqual(tuanjie.strip_prefix(blob), self.bundle)
            self.assertEqual(tuanjie.normalize(blob), self.bundle)

    def test_a_bare_container_is_recognised_and_left_whole(self):
        self.assertEqual(tuanjie.prefix_length(self.bundle), 0)
        self.assertEqual(tuanjie.strip_prefix(self.bundle), self.bundle)
        self.assertEqual(tuanjie.normalize(self.bundle), self.bundle)
        self.assertFalse(tuanjie.looks_prefixed(self.bundle))
        self.assertTrue(tuanjie.looks_prefixed(bytes(10) + self.bundle))

    def test_the_size_check_refuses_a_cut_that_is_not_a_whole_container(self):
        self.assertIsNone(tuanjie.strip_prefix(self.bundle[:-1]))         # a truncated container
        self.assertIsNone(tuanjie.strip_prefix(self.bundle + b'tail'))    # bytes after the container
        self.assertIsNone(tuanjie.strip_prefix(bytes(8) + self.bundle[:-1]))
        # normalize never raises and never guesses: unrecognised bytes come back unchanged.
        self.assertEqual(tuanjie.normalize(self.bundle[:-1]), self.bundle[:-1])

    def test_random_data_and_a_false_signature_are_not_mistaken_for_a_container(self):
        rnd = random.Random(7)
        junk = bytes(rnd.randrange(256) for _ in range(600))
        self.assertIsNone(tuanjie.strip_prefix(junk))
        self.assertEqual(tuanjie.normalize(junk), junk)
        # A signature whose recorded size does not reach the end of the file is refused.
        fake = tuanjie.SIGNATURE + struct.pack('>I', 8) + b'5.x.x\0' + b'2022.3.0f1\0' + struct.pack('>q', 999)
        self.assertIsNone(tuanjie.strip_prefix(fake))

    def test_a_minimal_synthetic_tuanjie_header_is_parsed(self):
        # The engine revision string carries Tuanjie's fork suffix; only the engine and version are named.
        bundle = synthetic('2022.3.62f3c1', bytes(48))
        self.assertEqual(tuanjie.prefix_length(bundle), 0)
        self.assertEqual(tuanjie.strip_prefix(bundle), bundle)
        self.assertEqual(tuanjie.strip_prefix(bytes(63) + bundle), bundle)
        self.assertIsNone(tuanjie.strip_prefix(bundle[:-2]))


@unittest.skipUnless(HAS_UNITYPY, 'UnityPy is not installed')
class TransparentLoadTests(unittest.TestCase):
    def _objects(self, env):
        return sorted((o.type.name, getattr(o.read(), 'm_Name', '')) for o in env.objects)

    def test_prefixed_bytes_and_path_read_the_same_as_the_bare_bundle(self):
        bundle = FIXTURE.read_bytes()
        base = self._objects(formats.load(bundle))
        self.assertEqual(self._objects(formats.load(bytes(41) + bundle)), base)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'asset.ab'
            path.write_bytes(bytes(17) + bundle)
            self.assertEqual(self._objects(formats.load(str(path))), base)
        # A normal bundle on disk is still read from its path, unchanged (regression guard).
        self.assertEqual(self._objects(formats.load(str(FIXTURE))), base)


class CommandTests(unittest.TestCase):
    def _run(self, argv):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = route(argv)
        return code, json.loads(stream.getvalue())

    def test_normalize_tuanjie_directory(self):
        bundle = FIXTURE.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'raw'
            (root / 'sub').mkdir(parents=True)
            (root / 'a.ab').write_bytes(bytes(40) + bundle)   # a prefixed bundle
            (root / 'sub' / 'b.ab').write_bytes(bundle)        # already standard UnityFS
            (root / 'notes.txt').write_bytes(b'not a bundle')  # not a container, skipped
            (root / 'broken.ab').write_bytes(bundle[:-5])      # signature but a size that does not match
            output = Path(tmp) / 'out'
            code, receipt = self._run(['source', 'normalize-tuanjie', '--source', str(root), '--output', str(output)])
            self.assertEqual((code, receipt['status']), (1, 'partial'))
            data = receipt['result']
            self.assertEqual(data['counts'], dict(total=4, normalized=1, passthrough=1, skipped=1, failed=1))
            self.assertEqual(data['offsets'], {'0': 1, '40': 1})
            self.assertEqual((output / 'a.ab').read_bytes(), bundle)
            self.assertEqual((output / 'sub' / 'b.ab').read_bytes(), bundle)
            self.assertFalse((output / 'notes.txt').exists())
            report = json.loads((output / 'tuanjie-normalize.json').read_text())
            self.assertEqual(report['contract'], 'grea-recovery-tuanjie-normalize/1')
            self.assertEqual(report['failures'][0]['source'], 'broken.ab')
            Draft202012Validator(REPORT_DOCUMENT).validate(report)

    def test_single_file_source(self):
        bundle = FIXTURE.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'one.ab'
            source.write_bytes(bytes(63) + bundle)
            output = Path(tmp) / 'out'
            code, receipt = self._run(['source', 'normalize-tuanjie', '--source', str(source), '--output', str(output)])
            self.assertEqual((code, receipt['status']), (0, 'ok'))
            self.assertEqual(receipt['result']['counts'], dict(total=1, normalized=1, passthrough=0, skipped=0, failed=0))
            self.assertEqual((output / 'one.ab').read_bytes(), bundle)

    def test_missing_source_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, receipt = self._run(
                ['source', 'normalize-tuanjie', '--source', str(Path(tmp) / 'nope'), '--output', str(Path(tmp) / 'out')]
            )
            self.assertEqual(code, 3)
            self.assertEqual(receipt['status'], 'blocked')
            self.assertEqual(receipt['error']['code'], 'TUANJIE_SOURCE')


if __name__ == '__main__':
    unittest.main()
