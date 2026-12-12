from pathlib import Path
import tempfile
import unittest

from grea.development.native_reference_stage import stage
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import sha, write_json


class NativeReferenceStageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.project = self.root / "Unity"
        self.assets = self.project / "Assets"
        self.assets.mkdir(parents=True)
        self.spec = self.root / "spec.json"
        self.out = self.root / "staged"
        self.old_guid = "a" * 32
        self.new_guid = "b" * 32
        self.original = (f"%YAML 1.1\nasset: {{fileID: -27, guid: {self.old_guid}, type: 3}}\n"
                         f"other: {{fileID: 16, guid: {'c' * 32}, type: 3}}\n").encode()
        self.consumer = self.assets / "View.prefab"
        self.consumer.write_bytes(self.original)
        self.target = self.assets / "Native.asset"
        self.target.write_bytes(self.original)
        self.target.with_suffix(".asset.meta").write_text(f"guid: {self.new_guid}\n")
        self.document = {
            "schemaVersion": 1, "retiredGuids": [self.old_guid],
            "objects": [{
                "sourceGuid": self.old_guid, "sourceLocalId": -27, "targetPath": "Assets/Native.asset",
                "targetGuid": self.new_guid, "targetLocalId": 21300000, "targetType": 2,
            }],
            "consumers": [{"path": "Assets/View.prefab", "sha256": sha(self.original)},
                          {"path": "Assets/Native.asset", "sha256": sha(self.original)}],
        }

    def test_native_staging_preserves_other_bytes_and_local_references(self):
        write_json(self.spec, self.document)
        result = stage(self.project, self.spec, self.out)
        self.assertEqual(result["references"], 2)
        self.assertEqual(result["nativeVerification"], "not_run")
        external = f"{{fileID: 21300000, guid: {self.new_guid}, type: 2}}".encode()
        legacy = f"{{fileID: -27, guid: {self.old_guid}, type: 3}}".encode()
        self.assertEqual((self.out / "candidate/Assets/View.prefab").read_bytes(),
                         self.original.replace(legacy, external))
        self.assertEqual((self.out / "candidate/Assets/Native.asset").read_bytes(),
                         self.original.replace(legacy, b"{fileID: 21300000}"))
        self.assertEqual(self.consumer.read_bytes(), self.original)
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_unknown_local_object_and_stale_consumer_are_rejected(self):
        self.document["objects"][0]["sourceLocalId"] = -29
        write_json(self.spec, self.document)
        with self.assertRaises(DevelopmentError) as missing:
            stage(self.project, self.spec, self.out)
        self.assertEqual(missing.exception.code, "NATIVE_REFERENCE_UNMAPPED")
        self.assertFalse((self.out / "reference-stage.json").exists())
        self.document["objects"][0]["sourceLocalId"] = -27
        self.document["consumers"][0]["sha256"] = "d" * 64
        write_json(self.spec, self.document)
        with self.assertRaises(DevelopmentError) as stale:
            stage(self.project, self.spec, self.root / "stale")
        self.assertEqual(stale.exception.code, "NATIVE_REFERENCE_CONSUMER")

    def test_target_guid_must_match_its_native_asset(self):
        self.document["objects"][0]["targetGuid"] = "e" * 32
        write_json(self.spec, self.document)
        with self.assertRaises(DevelopmentError) as error:
            stage(self.project, self.spec, self.out)
        self.assertEqual(error.exception.code, "NATIVE_REFERENCE_TARGET")
        self.assertFalse(self.out.exists())
