"""Compare serialized prefab members across Unity targets using ordered local references."""
import math
import struct
from pathlib import Path

from grea.recovery.io import encoded, read, sha
from grea.recovery.sources.unity_worker import decode_cached_texture, portable, texture_payload
from grea.recovery.unity.unity_sprite import _tight_mesh, rectangle_atlas_geometry


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sprite_pixels(texture, cache):
    raw = texture.read_typetree()
    width, height = raw['m_Width'], raw['m_Height']
    require(0 < width <= 8192 and 0 < height <= 8192 and width*height <= 16_777_216 and
            raw['m_MipCount'] == raw['m_ImageCount'] == 1 and raw['m_TextureDimension'] == 2,
            'Unsupported prefab Sprite texture dimensions or mip levels')
    payload = texture_payload(raw)
    if payload['kind'] == 'external-key-token-candidate':
        key = payload['key']
        pin = cache.get(key)
        require(pin and Path(pin['path']).name == key + '.txt', 'Missing exact texture cache key ' + key)
        data = read(Path(pin['path']), max_bytes=128*1024**2)
        require(sha(data) == pin['sha256'], 'Texture cache bytes changed')
        pixels, _ = decode_cached_texture(data, width, height, payload.get('blockSizeHint'), pin['format'])
    else:
        require(raw['m_TextureFormat'] == 4, 'Expected lossless RGBA32 Sprite texture')
        pixels = raw['image data']
        require(isinstance(pixels, bytes) and len(pixels) == width * height * 4, 'Expected bounded inline RGBA32 Sprite payload')
    return dict(width=width, height=height, rgbaSha256=sha(pixels), colorSpace=raw['m_ColorSpace'],
                sampler=raw['m_TextureSettings'])


def sprite_identity(obj, dereference, cache, textures):
    data = obj.read_typetree()
    rd = data['m_RD']
    require(not data.get('m_IsPolygon') and not rd.get('m_Bindpose') and not data.get('m_Bones') and not data.get('m_Skin')
            and not any(rd.get('m_BlendShapes', {}).values()), 'Unsupported skinned or deformed Sprite')
    atlas = dereference(obj, data['m_SpriteAtlas'])
    if atlas:
        require(atlas.type.name == 'SpriteAtlas', 'Wrong SpriteAtlas pointer')
        atlas_data = atlas.read_typetree()
        packed = [p for p in atlas_data['m_PackedSprites'] if dereference(atlas, p) == obj]
        matches = [value for key, value in atlas_data['m_RenderDataMap'] if key == data['m_RenderDataKey']]
        require(len(packed) == len(matches) == 1 and not atlas_data['m_IsVariant'], 'Ambiguous or variant SpriteAtlas entry')
        render = matches[0]
        texture = dereference(atlas, render['texture'])
    else:
        render = rd
        texture = dereference(obj, rd['texture'])
        # The target may retain the atlas packing bits after the texture was attached directly.
        require(render['settingsRaw'] in (64, 67, 3139) and
                data['m_Rect'] == render['textureRect'], 'Unsupported standalone Sprite packing or rect')
    require(texture and texture.type.name == 'Texture2D' and not render['alphaTexture']['m_PathID'] and
            not render.get('secondaryTextures') and render['downscaleMultiplier'] == 1 and
            render['textureRectOffset'] == {'x':0, 'y':0}, 'Unsupported Sprite texture binding')
    tid = (id(texture.assets_file), texture.path_id)
    if tid not in textures:
        textures[tid] = sprite_pixels(texture, cache)
    pixels = textures[tid]
    sprite = portable(data, [])
    region = render['textureRect']
    if atlas:
        rectangle_atlas_geometry(sprite, portable(render, []), pixels['width'], pixels['height'])
    else:
        require(all(math.isfinite(v) for v in region.values()) and 0 <= region['x'] and 0 <= region['y'] and
                0 < region['width'] <= pixels['width']-region['x'] and
                0 < region['height'] <= pixels['height']-region['y'], 'Sprite sampling rectangle is out of bounds')
    vertices, triangles = _tight_mesh(sprite)
    geometry = dict(rect=region, uv=render['uvTransform'], offset=data['m_Offset'], pivot=data['m_Pivot'],
                    border=data['m_Border'], ppu=data['m_PixelsToUnits'], extrude=data['m_Extrude'],
                    vertices=vertices, triangles=triangles, physics=data.get('m_PhysicsShape', []))
    return dict(type='Sprite', name=data['m_Name'], texture=pixels, geometrySha256=sha(encoded(geometry)))


def prefab_graph(root, resolve, caches):
    cache = {pin['key']:pin for pin in caches}
    slots, members, textures, sprites = {}, [], {}, {}

    def dereference(obj, p):
        file, local = obj.assets_file, p['m_PathID']
        if not local:
            require(p['m_FileID'] == 0, 'Nonlocal null prefab pointer')
            return None
        if p['m_FileID']:
            _, file = resolve(file, p['m_FileID'])
        require(local in file.objects, 'Missing prefab object')
        return file.objects[local]

    def identity(obj):
        return id(obj.assets_file), obj.path_id

    def remember(obj, slot):
        require(obj and identity(obj) not in slots and len(slots) < 8192, 'Duplicate or excessive prefab object')
        require(obj.serialized_type and obj.serialized_type.node, 'Prefab member has no serialized TypeTree')
        slots[identity(obj)] = slot
        data = obj.read_typetree()
        members.append((slot, obj, data))
        return data

    def visit(go, slot, depth):
        require(depth <= 128 and go.type.name == 'GameObject', 'Invalid prefab hierarchy')
        data = remember(go, slot)
        components = [dereference(go, p['component']) for p in data['m_Component']]
        require(components and components[0] and components[0].type.name in ('Transform', 'RectTransform'),
                'Prefab object has no leading transform')
        children = []
        for n, component in enumerate(components):
            value = remember(component, slot + '#' + str(n))
            require(dereference(component, value['m_GameObject']) == go, 'Prefab component owner differs')
            if n == 0:
                children = [dereference(component, ref) for ref in value['m_Children']]
        for n, child in enumerate(children):
            require(child and child.type.name in ('Transform','RectTransform'), 'Invalid child transform')
            visit(dereference(child, child.read_typetree()['m_GameObject']), slot + '/' + str(n), depth + 1)

    def reference(obj, p):
        target = dereference(obj, p)
        if not target:
            return None
        key = identity(target)
        if key in slots:
            return slots[key]
        if target.type.name == 'MonoScript':
            script = target.read()
            return dict(type='MonoScript', assembly=script.m_AssemblyName.removesuffix('.dll'),
                        namespace=script.m_Namespace, name=script.m_ClassName)
        if target.type.name == 'Sprite':
            if key not in sprites:
                # Bind the reference to its declared bundle member, even if two sprites have the same display name.
                addresses = [path for path, pointer in target.assets_file.container.items()
                             if pointer.file_id == 0 and pointer.path_id == target.path_id]
                require(len(addresses) == 1, 'Sprite has no unique member address')
                sprites[key] = dict(address=addresses[0], **sprite_identity(target, dereference, cache, textures))
            return sprites[key]
        raise ValueError('Unsupported external prefab reference ' + target.type.name)

    leaves = 0
    def fields(obj, value, depth=0):
        nonlocal leaves
        leaves += 1
        require(leaves <= 500_000 and depth <= 96, 'Prefab field budget exceeded')
        if isinstance(value, dict):
            if value.keys() == {'m_FileID','m_PathID'}:
                return {'$ref':reference(obj, value)}
            return {k:fields(obj, v, depth+1) for k,v in value.items()}
        if isinstance(value, (tuple, list)):
            return [fields(obj, item, depth+1) for item in value]
        if isinstance(value, bytes):
            return {'$bytes':sha(value), 'length':len(value)}
        if isinstance(value, float):
            return {'$float':struct.pack('>d', value).hex()}
        return value

    visit(root, '0', 0)
    objects = [dict(slot=slot, type=obj.type.name, fields=fields(obj, data)) for slot,obj,data in members]
    return dict(schemaVersion=1, objects=objects)


def matching_graph(source, target):
    """Unity may add serialized fields. Every original field, reference, array extent and slot must compare."""
    def matches(a, b):
        if type(a) is not type(b):
            return False
        if isinstance(a, list):
            return len(a) == len(b) and all(matches(x,y) for x,y in zip(a,b))
        if isinstance(a, dict):
            if any(k.startswith('$') for k in a):
                return a == b
            return a.keys() <= b.keys() and all(matches(v,b[k]) for k,v in a.items())
        return a == b

    if not (isinstance(source,dict) and isinstance(target,dict) and source.get('schemaVersion') == target.get('schemaVersion') == 1):
        return False
    objects = source.get('objects')
    if not (isinstance(objects,list) and 0 < len(objects) <= 8192 and
            all(isinstance(row,dict) and isinstance(row.get('fields'),dict) and row['fields'] for row in objects)):
        return False
    return objects[0].get('slot') == '0' and objects[0].get('type') == 'GameObject' and matches(source,target)
