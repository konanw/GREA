"""Interface pictures rendered by a real Unity Editor in batch mode, on GREA's own reference project (self-made).
Runs only on macOS with GREA_RUN_UNITY_PLAYER_TESTS=1 and the supported Editor installed; the first import of the
project takes about a minute and a half."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from grea.features.workflow.editors import find_editor

from . import samples

ENV = {"PYTHONPATH": str(samples.ROOT / "src"), "PYTHONUTF8": "1"}
EDITOR = find_editor() if sys.platform == "darwin" else None


def grea(*argv, timeout=3600):
    process = subprocess.run([sys.executable, "-m", "grea.cli", *map(str, argv)], capture_output=True, text=True,
                             encoding="utf-8", env=dict(os.environ, **ENV), timeout=timeout)
    return json.loads(process.stdout), process.returncode


@unittest.skipUnless(os.environ.get("GREA_RUN_UNITY_PLAYER_TESTS") == "1" and EDITOR,
                     "needs GREA_RUN_UNITY_PLAYER_TESTS=1 and the Unity Editor")
class RealEditor(unittest.TestCase):
    def test_reference_project_renders_offscreen_in_a_copy(self):
        temp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, temp)
        grea("legacy", "unity_reference", "prepare", "--output", temp / "reference")
        project = temp / "reference"
        self.assertTrue((project / "Assets").is_dir())
        before = sorted(str(p.relative_to(project)) for p in project.rglob("*"))
        # By default only the chosen main window is rendered; a root of zero size fills the screen, so it shows.
        result, code = grea("analyze", "prefab-shots", "--project", project, "--output", temp / "main")
        self.assertEqual(code, 0, result)
        main = json.loads((temp / "main" / "prefab-shots.json").read_text(encoding="utf-8"))
        self.assertEqual([Path(s["id"]).name for s in main["shots"]], ["ReferenceView"])
        self.assertGreater(main["shots"][0]["opaqueShare"], 0.05)
        result, code = grea("analyze", "prefab-shots", "--project", project, "--all", "--output", temp / "shots")
        self.assertEqual(code, 0, result)
        document = json.loads((temp / "shots" / "prefab-shots.json").read_text(encoding="utf-8"))
        shots = {Path(s["id"]).name: s for s in document["shots"]}
        self.assertTrue({"ButtonShell", "ModalShell", "ReferenceView"} <= set(shots), shots)
        self.assertTrue(all(s["status"] == "ok" for s in shots.values()))
        button = shots["ButtonShell"]
        with Image.open(temp / "shots" / button["image"]) as image:
            self.assertEqual(image.size, (750, 1334))
            pixel = image.convert("RGBA").getpixel((375, 667))
        # The button's Image colour in the Prefab is (0.15, 0.45, 0.7, 1); the window is centred on the picture.
        self.assertEqual(pixel, (38, 115, 178, 255))
        left, top, right, bottom = button["bounds"]
        self.assertAlmostEqual((left + right) / 2, 0.5, places=2)
        self.assertAlmostEqual((top + bottom) / 2, 0.5, places=2)
        self.assertGreater(button["opaqueShare"], 0)
        # The modal's content is hidden until the game shows it, so its picture holds nothing opaque.
        self.assertEqual(shots["ModalShell"]["opaqueShare"], 0.0)
        self.assertEqual(sorted(str(p.relative_to(project)) for p in project.rglob("*")), before)
        self.assertFalse((temp / "shots" / "project").exists())
        print(json.dumps(dict(main=main["timings"], every=document["timings"])))

    def test_particle_prefab_plays_into_a_gif(self):
        from grea.features.analyze.animations import render

        temp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, temp)
        project, output = temp / "Project", temp / "out"
        for folder in ("Assets/Effects", "Packages", "ProjectSettings"):
            (project / folder).mkdir(parents=True)
        (project / "Packages/manifest.json").write_text('{"dependencies": {}}', encoding="utf-8")
        (project / "Assets/Effects/Spark.prefab").write_text(PARTICLES, encoding="utf-8")
        output.mkdir()
        document = render(project, [], output, editor=EDITOR, limit=4)
        self.assertEqual(document["status"], "ok", document)
        row, = document["items"]
        self.assertEqual((row["kind"], row["part"]), ("particles", "effect"))
        with Image.open(output / row["gif"]) as image:
            self.assertGreater(image.n_frames, 10)
        self.assertEqual((project / "Packages/manifest.json").read_text(encoding="utf-8"), '{"dependencies": {}}')
        self.assertFalse((output / "project").exists())


PARTICLES = """%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &100
GameObject:
  serializedVersion: 6
  m_Component:
  - component: {fileID: 400}
  - component: {fileID: 19800}
  - component: {fileID: 19900}
  m_Name: Spark
  m_IsActive: 1
--- !u!4 &400
Transform:
  m_GameObject: {fileID: 100}
  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}
  m_LocalScale: {x: 1, y: 1, z: 1}
--- !u!198 &19800
ParticleSystem:
  m_GameObject: {fileID: 100}
  serializedVersion: 8
  lengthInSec: 2
  looping: 1
--- !u!199 &19900
ParticleSystemRenderer:
  m_GameObject: {fileID: 100}
  m_Enabled: 1
  m_Materials:
  - {fileID: 10301, guid: 0000000000000000f000000000000000, type: 0}
"""


if __name__ == "__main__":
    unittest.main()
