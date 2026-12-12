"""Resolve editable visual assets from original consumer PPtrs in a frozen Unity export."""
import base64
import math
from pathlib import Path

from PIL import Image

from grea.recovery.assets.spine import atlas_pages, binary_version
from grea.recovery.io import inside, sha
from grea.recovery.layout.standard import find_analysis
from grea.recovery.unity.unity_export_object_map import source_plan
from grea.recovery.unity.unity_native import document
from grea.recovery.unity.unity_sprite import _tight_mesh


def require(value, reason):
    if not value:
        raise ValueError(reason)


def payload(value):
    if isinstance(value, str):
        return value.encode('utf-8')
    if isinstance(value, dict) and value.get('$type') == 'bytes':
        raw = base64.b64decode(value['base64'], validate=True)
        require(value.get('bytes',len(raw))==len(raw) and value.get('sha256',sha(raw))==sha(raw), 'Typed byte payload changed')
        return raw
    return bytes(value)


def whole_pixel(value):
    require(isinstance(value, (int, float)) and math.isfinite(value), 'Atlas coordinate must be finite')
    rounded = round(value)
    require(abs(value - rounded) < 0.002, 'Atlas transform is off the source pixel grid')
    return rounded


def sprite_outline(data):
    """Decode the source position stream and triangle indices, without using a provider substitute mesh."""
    vertices, triangles = _tight_mesh(data)
    scale, pivot, rect = data['m_PixelsToUnits'], data['m_Pivot'], data['m_Rect']
    points = [dict(x=x*scale+(pivot['x']-.5)*rect['width'], y=y*scale+(pivot['y']-.5)*rect['height'])
              for x,y,_ in vertices]
    return points, triangles


def source_crop(image, sprite, rd):
    """Map logical pixel centers to the packed page with its original float32 UV transform."""
    r, p, ppu, uv = sprite['m_Rect'], sprite['m_Pivot'], sprite['m_PixelsToUnits'], rd['uvTransform']
    w, h = whole_pixel(r['width']), whole_pixel(r['height'])
    require(w > 0 and h > 0 and ppu > 0 and rd['downscaleMultiplier'] == 1
            and not rd.get('secondaryTextures') and rd['alphaTexture']['pathId'] == '0',
            'Unsupported scaled or multi-texture Sprite')
    flags = rd['settingsRaw']
    require(type(flags) is int and 0 <= flags <= 127 and flags & 1, 'Invalid source atlas packing flags')
    rotation = (flags >> 2) & 15
    require(rotation <= 3, 'Unsupported atlas rotation')
    fx, fy = rotation in (1,3), rotation in (2,3)
    require(uv['x'] == uv['z'] == ppu, 'Unsupported source atlas pixel scale')
    packed = rd['textureRect']
    left, bottom = uv['y'] - p['x']*w, uv['w'] - p['y']*h
    if fx:
        left = 2*packed['x']+packed['width']-left-w
    if fy:
        bottom = 2*packed['y']+packed['height']-bottom-h
    x, y = whole_pixel(left), whole_pixel(bottom)
    require(x >= 0 and y >= 0 and x+w <= image.width and y+h <= image.height,
            'Logical Sprite leaves its source texture')
    require(x-.002 <= packed['x'] and y-.002 <= packed['y']
            and packed['x']+packed['width'] <= x+w+.002 and packed['y']+packed['height'] <= y+h+.002,
            'Packed Sprite lies outside its logical image')
    result = image.crop((x, image.height-y-h, x+w, image.height-y))
    if fx:
        result = result.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if fy:
        result = result.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    return result


class ConsumerSources:
    def __init__(self, project):
        self.project = project
        self.lookup, _ = source_plan(project, [])
        self.by_id = {(self.lookup.docs[k[0]]['source']['sha256'], self.lookup.files[k[:2]]['name'], k[2]): k
                      for k in self.lookup.objects}
        require(len(self.by_id) == len(self.lookup.objects), 'Ambiguous object identity across typed inputs')
        self.images = {}
        path = find_analysis(project, 'texture-hydration.json')
        self.hydrated = document(path)['consumed'] if path.is_file() else []

    def identity(self, k):
        l = self.lookup
        return dict(container=l.docs[k[0]]['source']['sha256'], file=l.files[k[:2]]['name'], pathId=k[2],
                    rawSha256=l.objects[k]['rawSha256'])

    def select(self, row):
        k = self.by_id[row['container'], row['file'], row['pathId']]
        require(self.identity(k) == row, 'Source object identity or bytes differ')
        return k

    def ref(self, key, pointer, kind):
        k = self.lookup.target(key, pointer)
        require(k and self.lookup.objects[k]['type'] == kind, 'Unresolved original '+kind+' reference')
        return k

    def native(self, k):
        target = self.lookup.locate(k)
        require(target and target['asset'].startswith('Assets/'), 'No unique native asset for '+str(self.identity(k)))
        return target

    def texture(self, k):
        if k not in self.images:
            obj, target = self.lookup.objects[k], self.native(k)
            rows = [r for r in self.hydrated if r['sourceRawSha256'] == obj['rawSha256'] and
                    r['file'] == self.identity(k)['file'] and str(r['pathId']) == k[2]]
            with Image.open(inside(self.project, target['asset'])) as src:
                require(src.size == (obj['data']['m_Width'], obj['data']['m_Height']) and src.width*src.height <= 32_000_000,
                        'Target texture dimensions differ')
                image = src.convert('RGBA')
            pixels = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes()
            expected = {r['rgbaRawSha256'] for r in rows}
            if not expected and obj['data']['m_TextureFormat'] == 4:
                raw = payload(obj['data']['image data'])
                if len(raw) >= len(pixels):
                    expected.add(sha(raw[:len(pixels)]))
            require(expected == {sha(pixels)}, 'Target texture pixels differ from the source decode')
            self.images[k] = image
        return self.images[k]

    def atlas(self, key, folder, destination):
        atlas = self.lookup.objects[key]
        data = atlas['data']
        require(not data['m_IsVariant'], 'Variant atlas requires the master atlas')
        members = [self.ref(key, p, 'Sprite') for p in data['m_PackedSprites']]
        require(members and len(members) <= 8192 and len(members) == len(set(members)), 'Empty or duplicate source atlas members')
        rdmap = {(tuple(sorted(g.items())), i): v for (g,i), v in data['m_RenderDataMap']}
        require(len(members) == len(rdmap) == len(data['m_RenderDataMap']), 'Atlas render keys are ambiguous')
        rows = []
        names = set()
        folder.mkdir(parents=True)
        for k in members:
            obj = self.lookup.objects[k]
            s = obj['data']
            require(self.ref(k, s['m_SpriteAtlas'], 'SpriteAtlas') == key, 'Sprite references a different source atlas')
            g, i = s['m_RenderDataKey']
            rd = rdmap.pop((tuple(sorted(g.items())),i))
            tex = self.ref(key, rd['texture'], 'Texture2D')
            im = source_crop(self.texture(tex), s, rd)
            points, triangles = sprite_outline(s)
            name = obj['name']
            require(name and name not in names, 'Ambiguous source atlas Sprite name')
            names.add(name)
            filename = obj['rawSha256']+'.png'
            im.save(folder/filename)
            rows.append(dict(source=self.identity(k), original=self.native(k), name=name, path=destination+'/'+filename,
                             page=self.identity(tex), rgbaSha256=sha(im.tobytes()), size=dict(x=im.width,y=im.height),
                             pivot=s['m_Pivot'], border=s['m_Border'], ppu=s['m_PixelsToUnits'], points=points, triangles=triangles,
                             filter=self.lookup.objects[tex]['data']['m_TextureSettings']['m_FilterMode'],
                             srgb=self.lookup.objects[tex]['data']['m_ColorSpace']==1))
        require(names == set(data['m_PackedSpriteNamesToIndex']), 'Source atlas names differ from its members')
        return dict(source=self.identity(key), name=data['m_Tag'], path=destination+'/Atlas.spriteatlas', members=rows)

    def spine(self, component):
        obj = self.lookup.objects
        body = obj[component]['data']
        data = self.ref(component, body['skeletonDataAsset'], 'MonoBehaviour')
        skeleton = obj[data]['data']
        require(self.lookup.type_name(data) == 'Spine.Unity.SkeletonDataAsset' and not skeleton['skeletonDataModifiers'],
                'Unsupported or already modified source skeleton')
        binary = self.ref(data, skeleton['skeletonJSON'], 'TextAsset')
        raw = payload(obj[binary]['data']['m_Script'])
        version = binary_version(raw)
        require(version and version.startswith('3.8.'), 'Spine binary requires an explicitly supported runtime line')
        def check_text(k):
            path = self.native(k)['asset']
            require(inside(self.project, path).read_bytes() == payload(obj[k]['data']['m_Script']),
                    'Exported Spine text/binary differs from source')
            return path
        check_text(binary)
        pages = []
        typed_assets = [data, component]
        materials = [self.ref(component, body['m_Material'], 'Material')]
        for ptr in skeleton['atlasAssets']:
            atlas = self.ref(data, ptr, 'MonoBehaviour')
            require(self.lookup.type_name(atlas) == 'Spine.Unity.SpineAtlasAsset', 'Unsupported Spine atlas type')
            typed_assets.append(atlas)
            fields = obj[atlas]['data']
            text = self.ref(atlas, fields['atlasFile'], 'TextAsset')
            check_text(text)
            names = atlas_pages(payload(obj[text]['data']['m_Script']).decode('utf-8'))
            mats = [self.ref(atlas, m, 'Material') for m in fields['materials']]
            require(len(mats) == len(names), 'Spine atlas page/material count differs')
            for name, mat in zip(names,mats):
                refs = [v for n,v in obj[mat]['data']['m_SavedProperties']['m_TexEnvs'] if n == '_MainTex']
                require(len(refs) == 1, 'Spine atlas material has no unique main texture')
                tex = self.ref(mat, refs[0]['m_Texture'], 'Texture2D')
                require(Path(name).stem == obj[tex]['name'], 'Spine atlas page and original texture name differ')
                self.texture(tex)
                pages.append(dict(atlas=self.identity(atlas), atlasText=self.identity(text), material=self.native(mat),
                                  texture=self.native(tex), sourceTexture=self.identity(tex), name=name))
                materials.append(mat)
        require(pages, 'Spine atlas has no pages')
        result = dict(source=self.identity(component), target=self.native(component), data=self.native(data),
                      dataSource=self.identity(data), binary=self.identity(binary), binarySha256=sha(raw),
                      version=version, animation=body['startingAnimation'], skin=body['initialSkinName'], loop=body['startingLoop'],
                      scale=skeleton['scale'], material=self.native(materials[0]), pages=pages)
        return result, typed_assets, materials
