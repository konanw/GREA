from pathlib import Path
import os
import json
import plistlib
import tempfile
import unittest
from unittest.mock import patch
from grea.kernel.io import write_json
from grea.kernel.output_limits import digest_file
from grea.development.player import run
from grea.kernel.errors import DevelopmentError


class PlayerBoundaryTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'Self-authored POSIX process fixture')
    def test_actual_process_launch_modes_preserve_payload_and_record_arguments(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();app=root/'build/player/Test.app'
            (app/'Contents/MacOS').mkdir(parents=True)
            exe=app/'Contents/MacOS/Test'
            exe.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            exe.chmod(0o755)
            info=app/'Contents/Info.plist'
            info.write_bytes(plistlib.dumps({'CFBundleExecutable':'Test'}))
            manifest=root/'build/artifact-manifest.json'
            write_json(manifest,dict(schemaVersion=1,sourceSha256='a'*64,files=[dict(path=p.relative_to(root/'build').as_posix(),sha256=digest_file(p),bytes=p.stat().st_size) for p in (exe,info)]))
            for headless in (False,True):
                with self.subTest(headless=headless):
                    output=root/('headless' if headless else 'windowed')
                    result=run(manifest,output,expected=digest_file(manifest),headless=headless)
                    args=(output/'console.log').read_text().splitlines()
                    self.assertEqual(result['exitCode'],0)
                    self.assertFalse(result['stoppedByBudget'])
                    self.assertEqual('-batchmode' in args,headless)
                    self.assertEqual('-nographics' in args,headless)
                    self.assertEqual('-screen-width' in args,not headless)
                    self.assertIs(result['launch']['headless'],headless)
                    self.assertEqual(result['launch']['arguments'][1:],args)
                    self.assertTrue(json.loads((output/'process.json').read_text())['exited'])
                    self.assertEqual(digest_file(manifest),result['artifactManifestSha256'])
                    if headless:
                        self.assertIn('not validated',result['player'])
                        self.assertIsNone(result['launch']['requestedViewport'])
                    else:
                        self.assertEqual(args[args.index('-screen-width')+1],'750')
                        self.assertEqual(args[args.index('-screen-height')+1],'1334')
                        self.assertEqual(result['launch']['requestedViewport'],dict(width=750,height=1334))
            with patch('grea.development.player.subprocess.Popen') as process:
                with self.assertRaises(DevelopmentError) as error:
                    run(manifest,root/'bad',expected=digest_file(manifest),headless='yes')
                self.assertEqual(error.exception.code,'PLAYER_MODE')
                process.assert_not_called()

    def test_manifest_pin_payload_drift_and_unknown_files_reject_before_launch(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();app=root/'build/player/Test.app';(app/'Contents/MacOS').mkdir(parents=True)
            exe=app/'Contents/MacOS/Test';exe.write_bytes(b'self-authored non-executed fixture');exe.chmod(0o755)
            info=app/'Contents/Info.plist';info.write_bytes(plistlib.dumps({'CFBundleExecutable':'Test'}))
            manifest=root/'build/artifact-manifest.json'
            write_json(manifest,dict(schemaVersion=1,sourceSha256='a'*64,files=[dict(path=p.relative_to(root/'build').as_posix(),sha256=digest_file(p),bytes=p.stat().st_size) for p in (exe,info)]))
            with patch('grea.development.player.subprocess.Popen') as process:
                with self.assertRaises(DevelopmentError) as error:run(manifest,root/'run',expected='0'*64)
                self.assertEqual(error.exception.code,'PLAYER_MANIFEST_DRIFT')
                original=exe.read_bytes();exe.write_bytes(b'later change')
                with self.assertRaises(DevelopmentError) as error:run(manifest,root/'run',expected=digest_file(manifest))
                self.assertEqual(error.exception.code,'PLAYER_ARTIFACT_DRIFT')
                exe.write_bytes(original);(app/'Contents/unknown.txt').write_text('unowned')
                with self.assertRaises(DevelopmentError) as error:run(manifest,root/'run',expected=digest_file(manifest))
                self.assertEqual(error.exception.code,'PLAYER_UNKNOWN_FILE')
                process.assert_not_called()

    def test_bounded_launch_uses_portrait_design_size_and_records_request(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();app=root/'build/player/Test.app';(app/'Contents/MacOS').mkdir(parents=True)
            exe=app/'Contents/MacOS/Test';exe.write_bytes(b'non-executed launch-contract fixture');exe.chmod(0o755)
            info=app/'Contents/Info.plist';info.write_bytes(plistlib.dumps({'CFBundleExecutable':'Test'}))
            manifest=root/'build/artifact-manifest.json'
            write_json(manifest,dict(schemaVersion=1,sourceSha256='a'*64,files=[dict(path=p.relative_to(root/'build').as_posix(),sha256=digest_file(p),bytes=p.stat().st_size) for p in (exe,info)]))
            with patch('grea.development.player.subprocess.Popen') as process:
                process.return_value.pid=4321;process.return_value.wait.return_value=0
                result=run(manifest,root/'run',expected=digest_file(manifest))
                args=process.call_args.args[0]
                self.assertEqual(args[args.index('-screen-width')+1],'750')
                self.assertEqual(args[args.index('-screen-height')+1],'1334')
                self.assertEqual(result['launch']['requestedViewport'],dict(width=750,height=1334))
                self.assertEqual(result['status'],'ok')
