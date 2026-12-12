import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from grea.recovery import signatures, stage_contracts as contracts, structured
from grea.recovery.signatures import phase_signatures
from grea.recovery.io import encoded, load, read, sha, write_json
from grea.recovery.pipeline.package import convert_package, resume_package
from grea.recovery.sources.compiled import ParseError
from .fixtures import fixture


MISSING_NORMALIZE_FILES = {
    'names.py', 'prefab/prefab_completeness.py', 'sources/containers.py',
}


class StageContractTests(unittest.TestCase):
    def test_layout_tool_version_and_inventory_policy_do_not_invalidate_readers(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();shutil.copytree(contracts.ROOT,root/'source');base=root/'source'
            with patch.object(contracts,'ROOT',base):
                old=contracts.source_contracts()
                (base/'__init__.py').write_text('__version__="99.0.0"')
                (base/'layout/standard.py').write_text('# changed naming only')
                p=base/'io.py';p.write_text(p.read_text().replace('    from .output_limits import digest_file, check_inventory','    from .output_limits import digest_file, check_inventory\n    output_inventory_revision = 99'))
                self.assertEqual(contracts.source_contracts(),old)
                p=base/'sources/compiled.py';p.write_text(p.read_text()+'\n# reader changed\n')
                self.assertFalse(contracts.compatible(old,contracts.source_contracts(),'inspect'))
                p=base/'io.py';p.write_text(p.read_text().replace('max_depth=96','max_depth=95'))
                self.assertFalse(contracts.compatible(old,contracts.source_contracts(),'normalize'))

    def test_legacy_contracts_cannot_be_accepted_without_exact_known_io(self):
        current=contracts.source_contracts()
        saved={k:dict(files=dict(v['files'],**{'io.py':'0'*64})) for k,v in current.items()}
        self.assertFalse(contracts.compatible(saved,current,'inspect'))
        for v in saved.values():v['files']['io.py']=contracts.LEGACY_IO
        # Matching stored parser files alone cannot accept a newer core I/O contract.
        self.assertEqual(contracts.compatible(saved,current,'inspect'),
                         current['inspect']['core']['io'] == contracts.LEGACY_CORE)
        current['inspect']['core'] = {'io': contracts.LEGACY_CORE}
        self.assertTrue(contracts.compatible(saved,current,'inspect'))
        saved['inspect']['files']['sources/compiled.py']='1'*64
        self.assertFalse(contracts.compatible(saved,current,'inspect'))

    def test_legacy_file_comparison_requires_normalize_dependencies(self):
        libraries = {'Pillow': '12.2.0', 'texture2ddecoder': '1.0.6'}
        with patch.object(contracts, 'io_contract', return_value=contracts.LEGACY_CORE), \
                patch.object(contracts, 'version', side_effect=libraries.__getitem__):
            current = phase_signatures()
        saved = {stage: {'files': {'io.py': contracts.LEGACY_IO, **current[stage]['files']}}
                 for stage in ('inspect', 'normalize')}
        self.assertTrue(contracts.compatible(saved, current, 'normalize'))
        for name in sorted(MISSING_NORMALIZE_FILES):
            with self.subTest(file=name):
                files = saved['normalize']['files'].copy()
                files.pop(name, None)
                incomplete = dict(saved, normalize={'files': files})
                self.assertTrue(contracts.compatible(incomplete, current, 'inspect'))
                self.assertFalse(contracts.compatible(incomplete, current, 'normalize'))

    def test_changed_source_byte_budget_invalidates_both_saved_reader_stages(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();shutil.copytree(contracts.ROOT,root/'source');base=root/'source'
            with patch.object(contracts,'ROOT',base):
                saved=contracts.source_contracts()
                p=base/'io.py';text=p.read_text()
                # Change the original declaration, as a real reader-budget revision would.
                p.write_text(text.replace('MAX_BYTES = 32 * 1024 * 1024','MAX_BYTES = 16 * 1024 * 1024'))
                self.assertNotEqual(p.read_text(),text)
                current=contracts.source_contracts()
                for stage in ('inspect','normalize'):
                    self.assertFalse(contracts.compatible(saved,current,stage))

    def test_replan_reuses_checked_ir_without_source_reader_or_texture_decoder(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();source=root/'source';fixture(source)
            spec=root/'inputs.json';write_json(spec,dict(schemaVersion=1,sourceProfile='cocos-2.4.15-bundle',inputs=[dict(id='main',path=str(source),config='config.json')]))
            # fixture() produces a bundle with its config at its root.
            first=convert_package(None,'unity',root/'first',namespace='reuse',offline=True,input_set_path=spec)
            self.assertNotEqual(first['structuredRecovery']['status'],'failed')
            with patch('grea.recovery.sources.bundle.inspect',side_effect=AssertionError('source reader executed')),patch('grea.recovery.normalize.open_texture',side_effect=AssertionError('pixel decoder executed')):
                second=convert_package(None,'unity',root/'second',namespace='reuse',offline=True,input_set_path=spec,reuse_source_stages=root/'first')
            self.assertNotEqual(second['structuredRecovery']['status'],'failed',second['structuredRecovery'])
            self.assertFalse(second['sourceStageReuse']['sourceReaderExecuted'])
            self.assertEqual({r['stage'] for r in second['structuredRecovery']['reused']},{'inspect','normalize'})
            # Reused media are independent files, so editing an output never changes the frozen input.
            media=next(p for p in (root/'second/Structured/normalize').rglob('*.png'))
            original=root/'first/Structured/normalize'/media.relative_to(root/'second/Structured/normalize')
            self.assertNotEqual(media.stat().st_ino,original.stat().st_ino)


class SourceStageReuseSignatureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        fixture(self.root / 'source')
        self.spec = self.root / 'inputs.json'
        write_json(self.spec, dict(schemaVersion=1, sourceProfile='cocos-2.4.15-bundle',
                                   inputs=[dict(id='main', path='source', config='config.json')]))
        self.first = self.root / 'first'
        report = self.convert('first')
        self.assertTrue(report['completed'])
        self.assertNotEqual(report['structuredRecovery']['status'], 'failed', report['structuredRecovery'])
        self.signature_path = self.first / 'Structured/stage-signatures.json'

    def convert(self, name, **kwargs):
        return convert_package(None, 'unity', self.root / name, namespace='reuse',
                               offline=True, input_set_path=self.spec, **kwargs)

    def assert_reuse_requires_recompute(self, name):
        with self.assertRaises(ParseError) as error:
            self.convert(name, reuse_source_stages=self.first)
        self.assertEqual(error.exception.code, 'REPLAN_ALGORITHM_UNSUPPORTED')
        self.assertIn('without --reuse-source-stages', str(error.exception))
        self.assertIn('fresh output', str(error.exception))
        self.assertFalse((self.root / name / 'Structured/normalize').exists())

    def write_old_v2_signatures(self):
        saved = load(read(self.signature_path))
        normalize = saved['normalize']
        normalize['files'] = {name: digest for name, digest in normalize['files'].items()
                              if name not in MISSING_NORMALIZE_FILES}
        normalize['sha256'] = sha(encoded({key: normalize[key] for key in ('files', 'core', 'libraries')}))
        write_json(self.signature_path, saved)

    def test_old_v2_is_rejected_by_explicit_source_reuse(self):
        self.write_old_v2_signatures()
        self.assert_reuse_requires_recompute('old-v2')

    def test_old_v2_structured_checkpoint_reuses_only_verified_inspect(self):
        self.write_old_v2_signatures()
        manifest = self.first / 'Structured/normalize/manifest.json'
        original = read(manifest), read(self.signature_path)
        with patch.object(structured.bundle, 'inspect', side_effect=AssertionError('inspect re-run')), \
                patch.object(structured, 'normalize', side_effect=AssertionError('normalize re-run in frozen output')):
            result = structured.recover(self.first / 'InputTree', [], [], 'cocos-2.4.15-bundle',
                                        self.first, [], 'reuse')
        self.assertEqual([record['stage'] for record in result['reused']], ['inspect'])
        self.assertEqual(result['reason'], 'STAGE_ALGORITHM_CHANGED')
        self.assertIn('normalize', result['message'])
        self.assertIn('fresh output', result['message'])
        self.assertEqual((read(manifest), read(self.signature_path)), original)

    def test_old_v2_package_resume_requires_fresh_output(self):
        self.write_old_v2_signatures()
        with self.assertRaises(ParseError) as error:
            resume_package(self.first, self.spec, offline=True)
        self.assertEqual(error.exception.code, 'RESUME_ALGORITHM_CHANGED')
        self.assertEqual(error.exception.location, 'normalize')
        self.assertIn('fresh output', str(error.exception))

    def test_names_v1_pairs_cannot_bypass_file_verification(self):
        # The two historical allowlisted inspect/normalize hash pairs.
        pairs = {
            'names-v1-from': ('87e3c05e3e4c3398cc9b33cae2adb23ff114980b50af651c1ff08695817ab56e',
                              '64f902e01c423f08df594009669b9ee7ecb94c66af4fc2610b87c0b8c82eddfa'),
            'names-v1-c3': ('30f3edcd872a12cdd43f10bf6b266797b3cd3bdc014c5afadb05b61b8756e1b7',
                            'a324312d1a35ac0a85830fceb98fdfe57326d97d4b384f64c45d261b69ce66cb'),
        }
        saved = load(read(self.signature_path))
        for name, pair in pairs.items():
            with self.subTest(checkpoint=name):
                for stage, digest in zip(('inspect', 'normalize'), pair):
                    saved[stage] = {'sha256': digest}
                write_json(self.signature_path, saved)
                self.assert_reuse_requires_recompute(name)

    def test_single_file_changes_affect_only_declared_stages_and_source_reuse(self):
        cases = {
            'sources/bundle.py': {'inspect'},
            'normalize.py': {'normalize'},
            'pipeline/package.py': {'package'},
            'targets/unity.py': {'UnityProject-plan'},
            'targets/cocos.py': {'CocosProject-plan'},
            'targets/dynamic_ui.py': {'emit'},
            'prefab/prefab_completeness.py': {'normalize', 'package', 'UnityProject-plan', 'CocosProject-plan', 'emit'},
            'names.py': {'normalize', 'package', 'UnityProject-plan', 'CocosProject-plan', 'emit'},
            'sources/containers.py': {'normalize', 'package'},
        }
        base = self.root / 'algorithms'
        shutil.copytree(contracts.ROOT, base)
        saved = load(read(self.signature_path))
        with patch.object(contracts, 'ROOT', base), patch.object(signatures, '__file__', str(base / 'signatures.py')):
            self.assertEqual(phase_signatures(), saved)
            for index, (file, rejected) in enumerate(cases.items()):
                with self.subTest(file=file):
                    path = base / file
                    original = path.read_bytes()
                    path.write_bytes(original + b'\n# Alternate checkpoint implementation\n')
                    try:
                        current = phase_signatures()
                        self.assertEqual({stage for stage in saved if not contracts.compatible(saved, current, stage)},
                                         rejected)
                        if rejected & {'inspect', 'normalize'}:
                            self.assert_reuse_requires_recompute(f'changed-{index}')
                        else:
                            report = self.convert(f'changed-{index}', reuse_source_stages=self.first)
                            self.assertTrue(report['completed'])
                            self.assertFalse(report['sourceStageReuse']['sourceReaderExecuted'])
                            self.assertEqual({row['stage'] for row in report['structuredRecovery']['reused']},
                                             {'inspect', 'normalize'})
                    finally:
                        path.write_bytes(original)
