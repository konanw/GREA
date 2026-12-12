import hashlib
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from PIL import Image

from grea.features.asset.editable_consumers import bind_scripts, copy_editor_settings, pin, pin_missing_metadata, pin_sheet_ids
from grea.recovery.unity.unity_editable_bindings import attach_tables, stable_guid
from grea.recovery.unity.unity_editable_sources import payload, source_crop, whole_pixel
from grea.recovery.unity.unity_editable_shaders import project_shaders


def data_pin(path):
    return dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())


class SourcePixels(unittest.TestCase):
    def setUp(self):
        self.image=Image.new('RGBA',(6,5))
        self.image.putdata([(x,4-y,123,255) for y in range(5) for x in range(6)])
        self.sprite=dict(m_Rect=dict(width=2,height=3),m_Pivot=dict(x=.5,y=.5),m_PixelsToUnits=10)
        self.rd=dict(settingsRaw=65,downscaleMultiplier=1,alphaTexture=dict(pathId='0'),secondaryTextures=[],
                     textureRect=dict(x=2,y=1,width=2,height=3),uvTransform=dict(x=10,y=3,z=10,w=2.5))

    def test_source_pixels_not_image_top_left_and_independent_padding(self):
        result=source_crop(self.image,self.sprite,self.rd)
        self.assertEqual(result.getpixel((0,0)),(2,3,123,255))
        self.assertEqual(result.getpixel((1,2)),(3,1,123,255))
        self.rd['textureRect']=dict(x=2.25,y=1.5,width=1.5,height=2)
        self.assertEqual(source_crop(self.image,self.sprite,self.rd).tobytes(),result.tobytes())

    def test_reflection_is_about_the_original_packed_center(self):
        for rotation,pos in [(1,(3,3)),(2,(2,1)),(3,(3,1))]:
            with self.subTest(rotation=rotation):
                self.rd['settingsRaw']=65+(rotation<<2)
                self.assertEqual(source_crop(self.image,self.sprite,self.rd).getpixel((0,0))[:2],pos)
        self.rd['settingsRaw']=69
        self.rd['textureRect']=dict(x=2.25,y=1,width=1.5,height=3)
        self.assertEqual(source_crop(self.image,self.sprite,self.rd).getpixel((0,0))[:2],(3,3))

    def test_rejects_unproven_scaled_rotation_external_alpha_or_page(self):
        for patch in [dict(settingsRaw=81),dict(settingsRaw=256),dict(downscaleMultiplier=.5),
                      dict(secondaryTextures=[{}]),dict(alphaTexture=dict(pathId='2')),
                      dict(uvTransform=dict(x=10,y=.9,z=10,w=2.5)),
                      dict(textureRect=dict(x=1,y=1,width=3,height=3))]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                source_crop(self.image,self.sprite,dict(self.rd,**patch))

    def test_raw_binary_and_utf8_stay_distinct(self):
        self.assertEqual(payload({'base64':'/wA=','$type':'bytes'}),b'\xff\0')

    def test_rejects_half_pixels_and_nonfinite_coordinates(self):
        for value in (3.5, float('nan'), float('inf')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                whole_pixel(value)


class NativeIdentities(unittest.TestCase):
    def test_only_the_verified_packer_change_enters_authored_project_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); authored=root/'authored'; native=root/'native/ProjectSettings'
            authored.mkdir(); native.mkdir(parents=True)
            (authored/'EditorSettings.asset').write_bytes(b'EditorSettings:\r\n  m_SpritePackerMode: 0\r\n')
            (authored/'ProjectSettings.asset').write_text('original identity')
            (native/'EditorSettings.asset').write_text('EditorSettings:\n  m_SpritePackerMode: 4\n  other: 1\n')
            (native/'ProjectSettings.asset').write_text('ephemeral first-launch identity')
            (native/'Unrelated.asset').touch()
            output=root/'export'
            copy_editor_settings(authored,native.parent,output,True)
            self.assertEqual((output/'ProjectSettings/EditorSettings.asset').read_bytes(),
                             b'EditorSettings:\r\n  m_SpritePackerMode: 4\r\n')
            self.assertEqual((output/'ProjectSettings/ProjectSettings.asset').read_text(),'original identity')
            self.assertFalse((output/'ProjectSettings/Unrelated.asset').exists())

    def test_reader_identity_survives_a_changed_row_and_different_host_line_endings(self):
        source = '%YAML 1.1\n--- !u!1 &4\nGameObject:\n  m_Component:\n  - component: {fileID: 23}\n--- !u!114 &23\nMonoBehaviour:\n  m_GameObject: {fileID: 4}\n'
        with tempfile.TemporaryDirectory() as tmp:
            project=Path(tmp)
            scene=project/'Source.unity'
            binding=dict(target=dict(asset=scene.name,guid='a'*32,localId='23'),id=42)
            table=dict(path='Assets/Table.json',type='TableReader',bindings=[binding])
            ids=[]
            for ending,key in [('\n',42),('\r\n',43)]:
                scene.write_bytes(source.replace('\n',ending).encode())
                binding['id']=key
                attach_tables(project,[table],'Assets/Readers')
                ids.append(binding['readerLocalId'])
                raw=scene.read_bytes()
                self.assertIn(f"--- !u!114 &{ids[-1]}{ending}".encode(),raw)
                self.assertIn(f"component: {{fileID: {ids[-1]}}}".encode(),raw)
                self.assertIn(f'rowId: {key}'.encode(),raw)
                self.assertIn(b'target: {fileID: 23}',raw)
                with self.assertRaisesRegex(ValueError,'occupied'):
                    attach_tables(project,[table],'Assets/Readers')
                self.assertEqual(scene.read_bytes(),raw)
            self.assertEqual(*ids)

    def test_metadata_keeps_source_guids_and_separates_sheet_and_slice(self):
        with tempfile.TemporaryDirectory() as tmp:
            project=Path(tmp); directory=project/'Assets/Art'; directory.mkdir(parents=True)
            asset=directory/'a.png'; asset.touch()
            meta=directory/'a.png.meta'
            meta.write_text('guid: '+'a'*32+'\n      spriteID: '+'b'*32+'\n    spriteID: '+'c'*32+'\n    internalID: 0\n')
            pending='Assets/Native/Texture.asset'
            pin_missing_metadata(project,[pending])
            self.assertIn(stable_guid('Assets/Native'),(project/'Assets/Native.meta').read_text())
            self.assertFalse((project/(pending+'.meta')).exists())
            atlases=[dict(members=[dict(path='Assets/Art/a.png')])]
            pin_sheet_ids(project,atlases)
            self.assertIn('guid: '+'a'*32,meta.read_text())
            self.assertIn('      spriteID: '+'b'*32,meta.read_text())
            self.assertIn(stable_guid('sprite-sheet/Assets/Art/a.png'),meta.read_text())
            meta.write_text('other importer')
            with self.assertRaisesRegex(ValueError,'sheet identity'):
                pin_sheet_ids(project,atlases)

    def test_scalar_id_is_stable_across_machines(self):
        self.assertEqual(len(stable_guid('Assets/Content/Table.json')),32)
        self.assertNotEqual(stable_guid('Assets/X'),stable_guid('Assets/Y'))

    def test_only_selected_document_and_original_script_can_be_rebound(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp); root=p/'Assets';root.mkdir(); scene=root/'Test.unity'
            guid='a'*32; replacement='b'*32
            doc=lambda i:f'--- !u!114 &{i}\nMonoBehaviour:\n  m_Script: {{fileID: 11500000, guid: {guid}, type: 3}}\n'.encode()
            scene.write_bytes(b'%YAML 1.1\n'+doc(12)+doc(17))
            job=dict(scripts=[dict(type='Package.Widget',guid=guid)],scriptTargets=[
                dict(target=dict(asset='Assets/Test.unity',localId='17'),declaration=guid)])
            native=[dict(type='Package.Widget',guid=replacement,localId='-2')]
            bind_scripts(p,job,native)
            self.assertIn(doc(12),scene.read_bytes())
            self.assertIn(f'm_Script: {{fileID: -2, guid: {replacement}, type: 3}}'.encode(),scene.read_bytes())
            with self.assertRaisesRegex(ValueError,'MonoScript'):
                bind_scripts(p,job,native)
            job['scriptTargets'][0]['target']['localId']='9999'
            with self.assertRaisesRegex(ValueError,'absent'):
                bind_scripts(p,job,native)

    def test_candidate_source_bytes_are_rechecked(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'Program.shader';p.write_text('original');proof=data_pin(p);p.write_text('changed')
            with self.assertRaisesRegex(ValueError,'changed'):
                pin(proof)


class ShaderConversion(unittest.TestCase):
    def test_real_storage_identity_is_preserved_and_same_name_is_insufficient(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); project=root/'Project';(project/'Assets/Resources').mkdir(parents=True)
            original=project/'Assets/Resources/Shader.asset';original.write_text('old native')
            guid='9'*32;Path(str(original)+'.meta').write_text(f'guid: {guid}\n')
            mat=project/'Assets/M.mat'
            mat.write_text('%YAML\n  m_Shader: {fileID: 4800000, guid: '+guid+', type: 2}\n')
            shader=root/'program.shader';shader.write_text('Shader "A/B" {}\n')
            move=dict(target='Assets/Resources/Shader.asset',guid=guid)
            key=(0,'file','5')
            obj=dict(type='Shader',data=dict(m_ParsedForm=dict(m_Name='A/B')))
            lookup=SimpleNamespace(objects={key:obj},moves={'x':move},documents=lambda r:[('48','4800000','A/B')])
            src=SimpleNamespace(select=lambda s:key,lookup=lookup)
            spec=[dict(**data_pin(shader),source=dict(rawSha256='a'*64))]
            lookup.objects[(0,'file','6')]=obj
            with self.assertRaisesRegex(ValueError,'unique'):
                project_shaders(src,spec,project,pin)
            self.assertTrue(original.exists())
            del lookup.objects[(0,'file','6')]
            converted=project_shaders(src,spec,project,pin)
            self.assertEqual(converted[key]['guid'],guid)
            self.assertFalse(original.exists())
            self.assertEqual(original.with_suffix('.shader').read_bytes(),shader.read_bytes())
            self.assertIn('type: 3}',mat.read_text())
