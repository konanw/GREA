"""Own protocol examples: no shipped game data or source-engine runtime."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'src'))
from grea.features.asset.cocos_assets import decode_document, export_document, export_bundle, inventory_bundle, select_import, uuid_full, ParseError

PLAIN = [1, [], [], [['cc.Node', ['_name'], 2]], [[0, 0, 2]], [[0, 'root']], [], [], [], [], []]
REFERENCES = [1, ['00'+'A'*20], [], [['cc.Node', ['_name','child','texture'], 3,0,1,6]],
              [[0,0,1,2,2],[0,0,2]], [[0,'root',1,0],[1,'child'],0], [], [], [0], ['texture'], [0]]

class CocosAssetsTests(unittest.TestCase):
    def test_plain_object_and_reference_graph(self):
        self.assertEqual(decode_document(PLAIN), {'root':0,'instances':[{'__type__':'cc.Node','_name':'root'}]})
        result=decode_document(REFERENCES)
        self.assertEqual(result['instances'][0]['child'], {'__id__':1})
        self.assertEqual(result['instances'][0]['texture'], {'__uuid__':'00000000-0000-0000-0000-000000000000'})
        self.assertEqual(result['instances'][1]['_name'], 'child')

    def test_explicit_version_unknown_kind_and_bounds(self):
        variants=[]
        item=copy.deepcopy(PLAIN); item[0]=999; variants.append((item,'UNSUPPORTED_VERSION'))
        item=copy.deepcopy(REFERENCES); item[3][0][-1]=99; variants.append((item,'UNSUPPORTED_KIND'))
        item=copy.deepcopy(REFERENCES); item[5][0][2]=20; variants.append((item,'INDEX_OUT_OF_RANGE'))
        item=copy.deepcopy(PLAIN); item[4][0][1]=80; variants.append((item,'INDEX_OUT_OF_RANGE'))
        item=copy.deepcopy(REFERENCES); item[10][0]=1; variants.append((item,'INDEX_OUT_OF_RANGE'))
        for document,code in variants:
            with self.subTest(code=code), self.assertRaises(ParseError) as caught: decode_document(document)
            self.assertEqual(caught.exception.code,code)

    def test_pack_has_explicit_ordinals_and_texture_adapter(self):
        pack=PLAIN[:5]+[[PLAIN[5:],PLAIN[5:]]]
        decoded=decode_document(pack, adapter='cocos-2.4-pack-v1')
        self.assertEqual([e['pack_section_ordinal'] for e in decoded['sections']],[0,1])
        self.assertEqual(decoded['sections'][1]['document']['instances'][0]['_name'],'root')
        self.assertEqual(decode_document({'type':'cc.Texture2D','data':'a|b'},adapter='cocos-2.4-texture-pack-v1')['sections'][1]['data'],'b')

    def test_bundle_selects_configured_version_and_records_pack_ordinal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve(); bundle=root/'bundle'; folder=bundle/'import'/'pa'; folder.mkdir(parents=True)
            pack=PLAIN[:5]+[[PLAIN[5:],PLAIN[5:]]]
            (folder/'packA.good.json').write_text(json.dumps(pack))
            (folder/'packA.old.json').write_text('[999]')
            config=bundle/'config.json';config.write_text(json.dumps({'uuids':['00'+'A'*20,'01'+'A'*20],
                'packs':{'packA':[1,0]},'versions':{'import':['packA','good']}}))
            report=export_bundle(config,[0],root/'out')
            self.assertEqual(report['selection']['assets'][0]['asset_index'],0)
            self.assertEqual(report['selection']['assets'][0]['pack_section_ordinal'],1)
            self.assertEqual(report['selection']['assets'][0]['version'],'good')
            with self.assertRaises(ParseError) as caught:select_import(bundle,'packA')
            self.assertEqual(caught.exception.code,'AMBIGUOUS_SELECTION')
            self.assertFalse((root/'bad-out').exists())
            with self.assertRaises(ParseError):export_bundle(config,[9],root/'bad-out')
            self.assertFalse((root/'bad-out').exists())

    def test_literal_identities_follow_the_engine_decode_rule(self):
        # Only the 22-character compressed form is expanded; other strings are the identity itself.
        self.assertEqual(uuid_full('00'+'A'*20,'$'),'00000000-0000-0000-0000-000000000000')
        self.assertEqual(uuid_full('1151bdae8','$'),'1151bdae8')
        self.assertEqual(uuid_full('c7f83170-516b-4219-a122-99360fdae13','$'),'c7f83170-516b-4219-a122-99360fdae13')
        for invalid in ('', 'zz'+'A'*20, '../escape', 'a b', 'x'*65, '-leading'):
            with self.subTest(value=invalid), self.assertRaises(ParseError) as caught: uuid_full(invalid,'$')
            self.assertEqual(caught.exception.code,'INVALID_UUID')

    def test_pack_export_decodes_only_the_selected_section(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve(); bundle=root/'bundle'; folder=bundle/'import'/'pa'; folder.mkdir(parents=True)
            # The second section is corrupt; selecting the first must not depend on it.
            (folder/'packA.v1.json').write_text(json.dumps(PLAIN[:5]+[[PLAIN[5:],[[[99,'bad']],0,0,[],[],[]]]]))
            config=bundle/'config.json';config.write_text(json.dumps({'uuids':['00'+'A'*20,'short1d'],
                'packs':{'packA':[0,1]},'versions':{'import':['packA','v1']}}))
            report=export_bundle(config,[0],root/'out')
            self.assertEqual(report['selection']['assets'][0]['pack_section_ordinal'],0)
            document=json.loads((root/'out'/'00000000-0000-0000-0000-000000000000.json').read_text())
            self.assertEqual(document['document']['instances'][0]['_name'],'root')
            with self.assertRaises(ParseError):export_bundle(config,[1],root/'bad')
            self.assertFalse((root/'bad').exists())

    def test_inventory_reads_every_asset_and_reports_redirects_failures_and_native_payloads(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve(); remote=root/'remote'; bundle=remote/'game'; other=remote/'other'
            for folder in (bundle/'import'/'pa', bundle/'import'/'te', bundle/'import'/'02', bundle/'import'/'03', bundle/'import'/'06',
                           bundle/'native'/'01', bundle/'native'/'02', bundle/'native'/'05', bundle/'native'/'sh', other/'native'/'05'): folder.mkdir(parents=True)
            two='02'+'A'*20; three='03'+'A'*20; six='06'+'A'*20
            (bundle/'import'/'pa'/'packA.p1.json').write_text(json.dumps(PLAIN[:5]+[[PLAIN[5:],PLAIN[5:]]]))
            (bundle/'import'/'te'/'texB.t1.json').write_text(json.dumps({'type':'cc.Texture2D','data':'0,9729|1,9729'}))
            (bundle/'import'/'02'/'02000000-0000-0000-0000-000000000000.s1.json').write_text(json.dumps(REFERENCES))
            (bundle/'import'/'03'/'03000000-0000-0000-0000-000000000000.s1.json').write_text('[999]')
            (bundle/'import'/'06'/'06000000-0000-0000-0000-000000000000.s1.json').write_text(json.dumps({'__type__':'cc.TTFFont','_name':'title'}))
            (bundle/'native'/'01'/'01000000-0000-0000-0000-000000000000.n1.astc').write_bytes(b'texture')
            (bundle/'native'/'02'/'02000000-0000-0000-0000-000000000000.n2.mp3').write_bytes(b'audio')
            font=bundle/'native'/'06'/'06000000-0000-0000-0000-000000000000.n6'; font.mkdir(parents=True); (font/'title.ttf').write_bytes(b'font')
            (other/'native'/'05'/'shared.bin').write_bytes(b'shared')
            (bundle/'native'/'05'/'05000000-0000-0000-0000-000000000000.n5.astc').symlink_to(other/'native'/'05'/'shared.bin')
            (bundle/'native'/'sh'/'short1d.n7.astc').symlink_to(root/'outside.bin'); (root/'outside.bin').write_bytes(b'outside')
            config=bundle/'config.x.json'; config.write_text(json.dumps({'name':'game','importBase':'import','nativeBase':'native',
                'uuids':['00'+'A'*20,'01'+'A'*20,two,three,'04'+'A'*20,'05'+'A'*20,six,'short1d'],
                'types':['cc.Prefab','cc.Texture2D','cc.AudioClip','cc.TTFFont'],
                'paths':{'0':['ui/panel',0],'1':['tex/a',1],'2':['audio/hit',2],'3':['ui/broken',0],'5':['tex/b',1],'6':['font/title',3]},
                'packs':{'packA':[0,4],'texB':[1,5]},'deps':['other'],'redirect':[7,0],
                'versions':{'import':['packA','p1','texB','t1',2,'s1',3,'s1',6,'s1'],'native':[1,'n1',2,'n2',5,'n5',6,'n6',7,'n7']}}))
            # Without an alias root an alias that leaves the bundle is a missing native payload.
            strict=inventory_bundle(config,root/'strict')
            self.assertEqual(strict['byType']['cc.Texture2D'],dict(assets=2,read=2,redirected=0,failed=0,nativeDeclared=2,nativePresent=1))
            report=inventory_bundle(config,root/'out',alias_root=remote)
            self.assertEqual(report['status'],'partial')
            self.assertEqual(report['totals'],dict(assets=8,read=6,redirected=1,failed=1,nativeDeclared=4,nativePresent=4))
            self.assertEqual(report['byType']['cc.Prefab'],dict(assets=2,read=1,redirected=0,failed=1,nativeDeclared=0,nativePresent=0))
            # An asset without a declared path is grouped by the class its record decodes to.
            self.assertEqual(report['byType']['cc.Node']['read'],1); self.assertEqual(report['byType']['(undeclared)']['redirected'],1)
            self.assertEqual(report['byType']['cc.Texture2D']['nativePresent'],2)
            self.assertEqual([(p['id'],p['form'],p['status']) for p in report['packs']],
                             [('packA','cocos-2.4-pack-v1','read'),('texB','cocos-2.4-texture-pack-v1','read')])
            self.assertEqual([(f['code'],f['count'],f['types'],f['example']['index']) for f in report['failures']],[('UNSUPPORTED_VERSION',1,{'cc.Prefab':1},3)])
            self.assertEqual(report['redirectedTo'],{'other':1})
            self.assertEqual(report['nativeExtensions'],{'astc':2,'mp3':1,'ttf':1})
            self.assertEqual({c['name']:c['instances'] for c in report['classes']},{'cc.Node':4,'cc.Texture2D':2,'cc.TTFFont':1})
            rows=[json.loads(line) for line in (root/'out'/'assets.jsonl').read_text().splitlines()]
            self.assertEqual([(r['index'],r['storage'],r['status'],r['form']) for r in rows],[
                (0,'pack','read','cocos-2.4-pack-v1'),(1,'pack','read','cocos-2.4-texture-pack-v1'),(2,'single','read','cocos-2.4-compiled-v1'),
                (3,'single','failed','cocos-2.4-compiled-v1'),(4,'pack','read','cocos-2.4-pack-v1'),(5,'pack','read','cocos-2.4-texture-pack-v1'),
                (6,'single','read','cocos-2.4-plain-v1'),(7,'redirect','redirected',None)])
            self.assertEqual(rows[4]['rootClass'],'cc.Node'); self.assertIsNone(rows[4]['type'])
            self.assertEqual(rows[5]['native'],dict(present=True,extension='astc',bytes=6,alias=True))
            self.assertEqual(rows[6]['native']['extension'],'ttf'); self.assertIsNone(rows[7]['native'])
            self.assertEqual(report['outputs'][0]['rows'],8)
            # The alias root must contain the bundle, and outputs never land inside the source.
            for arguments in (dict(alias_root=other),):
                with self.assertRaises(ParseError):inventory_bundle(config,root/'rejected',**arguments)
            with self.assertRaises(ParseError):inventory_bundle(config,bundle/'inside')
            self.assertFalse((root/'rejected').exists())

    def test_budget_truncated_tables_invalid_numbers_and_links(self):
        with self.assertRaises(ParseError):decode_document(PLAIN,max_depth=1)
        item=copy.deepcopy(PLAIN);item[5][0][1]=float('inf')
        with self.assertRaises(ParseError):decode_document(item)
        item=copy.deepcopy(REFERENCES);item[8]=[]
        with self.assertRaises(ParseError):decode_document(item)
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve(); source=root/'source.json';source.write_text(json.dumps(PLAIN))
            linked=root/'linked';linked.symlink_to(source)
            with self.assertRaises(ParseError):export_document(linked,root/'new')
            with self.assertRaises(ParseError):export_document(source,root/'new',max_bytes=2)
            self.assertFalse((root/'new').exists())
            with self.assertRaises(ParseError):export_document(source,root/'small-output',max_output_bytes=2)
            self.assertFalse((root/'small-output').exists())

    def test_invalid_unicode_is_structured_and_does_not_create_candidate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve();source=root/'bad.json';item=copy.deepcopy(PLAIN)
            item[5][0][1]='\ud800';source.write_text(json.dumps(item))
            with self.assertRaises(ParseError) as caught:export_document(source,root/'out')
            self.assertEqual(caught.exception.code,'INVALID_UNICODE')
            self.assertFalse((root/'out').exists())

    def test_create_only_output_and_source_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary).resolve(); source=root/'source.json'; source.write_text(json.dumps(PLAIN))
            output=root/'candidate'; report=export_document(source,output)
            self.assertEqual(report['status'],'complete')
            self.assertTrue(report['source']['sha256']); self.assertTrue(report['outputs'][0]['sha256'])
            with self.assertRaises(ParseError) as caught: export_document(source,output)
            self.assertEqual(caught.exception.code,'OUTPUT_EXISTS')
            bad=root/'bad.json'; bad.write_text('[999]')
            with self.assertRaises(ParseError): export_document(bad,root/'not-created')
            self.assertFalse((root/'not-created').exists())
            self.assertEqual(json.loads(source.read_text()),PLAIN)

if __name__=='__main__': unittest.main()
