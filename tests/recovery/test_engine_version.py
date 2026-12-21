import tempfile,unittest
from pathlib import Path
from .fixtures import fixture
from grea.recovery.io import read,write_json,load,sha
from grea.recovery.sources.engine_facts import inspect
from grea.recovery.pipeline.package import convert_package


class EngineVersionTests(unittest.TestCase):
    def test_literals_in_comments_strings_or_other_objects_do_not_prove_cc_engine_version(self):
        with tempfile.TemporaryDirectory()as t:
            root=Path(t).resolve();p=root/'source.js'
            p.write_text('const text="cc.ENGINE_VERSION=\\\"2.4.11\\\""; /* cc.ENGINE_VERSION="2.4.11"; */ other.ENGINE_VERSION="2.4.11"; throw Error("never execute");')
            self.assertEqual(inspect(p)['facts'],[])
            p.write_text('const label="中文"; wrapper.CocosEngine=cc.ENGINE_VERSION="2.4.11"; throw Error("never execute");')
            result=inspect(p);self.assertFalse(result['sourceCodeExecuted']);self.assertEqual(len(result['facts']),1)
            fact=result['facts'][0];span=fact['sourceBytes'];self.assertEqual(sha(read(p)[span['start']:span['end']]),fact['sha256'])
            self.assertEqual(fact['version'],'2.4.11')

    def test_legacy_settings_are_literal_ast_data_and_calls_are_rejected(self):
        with tempfile.TemporaryDirectory()as t:
            p=Path(t).resolve()/'source.js'
            p.write_text('cc.ENGINE_VERSION="2.1.2";window._CCSettings={platform:"wechatgame",flag:!0,values:[-2,3,null]};throw Error("never execute");')
            result=inspect(p,True)
            self.assertEqual(result['settings'][0]['data'],{'platform':'wechatgame','flag':True,'values':[-2,3,None]})
            self.assertFalse(result['sourceCodeExecuted'])
            p.write_text('cc.ENGINE_VERSION="2.1.2";window._CCSettings={value:doNotCall()};')
            with self.assertRaises(ValueError):inspect(p,True)

    def test_large_minified_package_still_resolves_masks_and_launch_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp).resolve()/'game.js'
            registration = b'registerNode({type:"node",position:{x:0,y:0},visible:true});'
            mask = b'function marker(){cc.Class({name:"cc.Mask"});}'
            settings = b'window._CCSettings={launchScene:"db://assets/main.fire"};'
            p.write_bytes(registration * 120_000 + mask + settings)
            result = inspect(p, include_settings=True, include_masks=True)
            self.assertEqual(result['maskFactories'][0]['sha256'], sha(mask))
            self.assertEqual(result['settings'][0]['sha256'], sha(settings[:-1]))

    def test_version_evidence_is_consumed_by_auto_package_source_profile(self):
        with tempfile.TemporaryDirectory()as t:
            root=Path(t).resolve();config=fixture(root/'source');data=load(read(config));data.pop('engineVersion');write_json(config,data)
            (config.parent/'game.js').write_text('cc.ENGINE_VERSION="2.4.11"; throw Error("never execute");')
            report=convert_package(config.parent,'unity6',root/'out')
            self.assertTrue(report['sourceCodeParserExecuted']);self.assertEqual(report['structuredRecovery']['sourceProfile'],'cocos-2.4.15-bundle')
            self.assertNotEqual(report['structuredRecovery']['status'],'failed',report['structuredRecovery'])
            inspected=load(read(root/'out/Structured/inspect/source-manifest.json'));self.assertEqual(inspected['sourceVersion'],'2.4.11')
            self.assertTrue((root/'out/UnityProject/manifest.json').exists());self.assertFalse((root/'out/CocosProject').exists())


if __name__=='__main__':unittest.main()
