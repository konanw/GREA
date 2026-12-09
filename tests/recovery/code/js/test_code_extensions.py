"""Generic code-profile extensions loaded from explicitly configured external roots."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from grea.recovery.code.js import code_profiles
from grea.recovery.io import encoded
from grea.recovery.sources.compiled import ParseError

SOURCE = b"function sample(){return 1;}\n"


def write_extension(root, extension_id="sample_project", *, provider=True):
    folder = root / extension_id
    (folder / "code_profiles").mkdir(parents=True)
    profile = dict(profileName="sample-profile-v1", schemaVersion=1,
                   sourceSha256=hashlib.sha256(SOURCE).hexdigest(), sourceBytes=len(SOURCE))
    profile_raw = encoded(profile)
    (folder / "code_profiles/sample-profile-v1.json").write_bytes(profile_raw)
    metadata = dict(schemaVersion=1, extensionId=extension_id, scope="project-specific",
                    defaultEnabled=False, explicitOptIn=True,
                    profiles=[dict(profileName="sample-profile-v1", resource="code_profiles/sample-profile-v1.json",
                                   bytes=len(profile_raw), sha256=hashlib.sha256(profile_raw).hexdigest())])
    if provider:
        metadata["configurationProfile"] = dict(providerModule="configuration", generatorFiles=[
            f"extensions/{extension_id}/extension.json", f"extensions/{extension_id}/configuration.py"])
        (folder / "configuration.py").write_text(f"EXTENSION_ID = {extension_id!r}\nLOADED = True\n")
    (folder / "extension.json").write_bytes(encoded(metadata))
    return folder


class ExternalExtensionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.root = Path(self.temp.name).resolve()
        self.extensions = self.root / "extensions"
        write_extension(self.extensions)
        self.source = self.root / "source.js"
        self.source.write_bytes(SOURCE)
        self.env = patch.dict(os.environ, {"GREA_CODE_EXTENSIONS": str(self.extensions)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        sys.modules.pop("grea_code_extensions.sample_project.configuration", None)
        self.temp.cleanup()

    def test_grea_ships_no_project_extension(self):
        with patch.dict(os.environ, {"GREA_CODE_EXTENSIONS": ""}):
            self.assertEqual(code_profiles.profile_capabilities(), {"profiles": [], "extensions": []})

    def test_external_profile_is_listed_and_selected_explicitly(self):
        capabilities = code_profiles.profile_capabilities()
        self.assertEqual(capabilities["profiles"], ["sample-profile-v1"])
        self.assertEqual(capabilities["extensions"][0]["scope"], "project-specific")
        raw = code_profiles.load_profile("sample-profile-v1", self.source)
        self.assertEqual(json.loads(raw)["profileName"], "sample-profile-v1")
        self.source.write_bytes(b"drifted")
        with self.assertRaises(ParseError) as caught:
            code_profiles.load_profile("sample-profile-v1", self.source)
        self.assertEqual(caught.exception.code, "CODE_PROFILE_SOURCE_IDENTITY")

    def test_listing_does_not_execute_provider_but_selection_loads_it_from_its_root(self):
        code_profiles.profile_capabilities()
        self.assertNotIn("grea_code_extensions.sample_project.configuration", sys.modules)
        module = code_profiles.configuration_provider()
        self.assertTrue(module.LOADED)
        self.assertEqual(code_profiles.extension_file("extensions/sample_project/configuration.py"),
                         self.extensions / "sample_project/configuration.py")

    def test_relative_or_missing_roots_and_duplicate_ids_are_rejected(self):
        for value in ("relative/path", str(self.root / "missing")):
            with self.subTest(value=value), patch.dict(os.environ, {"GREA_CODE_EXTENSIONS": value}):
                with self.assertRaises(ParseError) as caught:
                    code_profiles.profile_capabilities()
                self.assertEqual(caught.exception.code, "CODE_EXTENSION_ROOT")
        second = self.root / "second"
        write_extension(second)
        with patch.dict(os.environ, {"GREA_CODE_EXTENSIONS": os.pathsep.join((str(self.extensions), str(second)))}):
            with self.assertRaises(ParseError) as caught:
                code_profiles.profile_capabilities()
            self.assertEqual(caught.exception.code, "CODE_EXTENSION_DUPLICATE")

    def test_unknown_profile_is_rejected_before_reading_source(self):
        with self.assertRaises(ParseError) as caught:
            code_profiles.load_profile("unknown-profile-v1", "missing-source.js")
        self.assertEqual(caught.exception.code, "CODE_PROFILE_UNKNOWN")


if __name__ == "__main__":
    unittest.main()
