"""Self-made inputs for the conversion checks of an installed plugin: no game material, no Unity, no encoder.

`cocos_package` copies examples/cocos-shop and stores one picture as ASTC only. `unity_bundle` writes an AssetBundle in
the format of Unity 2021.3 from the type definitions that UnityPy ships; no Unity version wrote or checked it."""
import json
import math
from pathlib import Path
import shutil
import struct

ROOT = Path(__file__).resolve().parents[1]
UNITY_VERSION = '2021.3.30f1'
COLOR = (214, 150, 40, 255)
TABLE = [dict(id=1, price=6), dict(id=2, price=30)]
POSITION = dict(x=1.0, y=2.0, z=0.0)
RATE = 8000
TONE = b''.join(struct.pack('<h', round(8000 * math.sin(math.tau * 440 * i / RATE))) for i in range(800))


def astc_blocks(width, height):
    """One block of constant COLOR for every 4x4 pixels (an ASTC "void extent" block without a defined extent)."""
    block = bytes.fromhex('fcfdffffffffffff') + struct.pack('<4H', *(value * 257 for value in COLOR))
    return block * (math.ceil(width / 4) * math.ceil(height / 4))


def cocos_package(destination):
    """Copy of the example shop in which the panel picture exists only as an ASTC file."""
    shutil.copytree(ROOT / 'examples/cocos-shop', destination)
    picture = Path(destination) / 'native/00/00000000-0000-4000-8000-000000000030.b.png'
    size = struct.unpack('>II', picture.read_bytes()[16:24])
    header = bytes.fromhex('13aba15c') + bytes((4, 4, 1)) + b''.join(v.to_bytes(3, 'little') for v in (*size, 1))
    picture.with_suffix('.astc').write_bytes(header + astc_blocks(*size))
    picture.unlink()


def sound_bank():
    """TONE as an FSB5 bank of one PCM16 mono sample at 8000 Hz: the container Unity uses, which only FMOD decodes."""
    sample = (1 << 1) | (len(TONE) // 2 << 34)  # frequency index 1 is 8000 Hz; one channel; data at offset 0
    data = TONE.ljust((len(TONE) + 31) // 32 * 32, b'\0')
    names = bytes(28)  # pads the header to 96 bytes
    return struct.pack('<4s6I', b'FSB5', 1, 1, 8, len(names), len(data), 2) + bytes(32) + struct.pack('<Q', sample) + names + data


def _pointer(path_id):
    return dict(m_FileID=0, m_PathID=path_id)


def _objects(resource, sound_bytes):
    """(path id, class id, fields) of every object in the bundle."""
    texture = astc_blocks(8, 8)
    addresses = {'coin.png': 4, 'pricetable.json': 5, 'sample.prefab': 2, 'tone.wav': 6}
    entry = lambda path_id: dict(preloadIndex=0, preloadSize=0, asset=_pointer(path_id))
    return [
        (1, 142, dict(m_Name='sample', m_PreloadTable=[],
                      m_Container=[('assets/sample/' + name, entry(path_id)) for name, path_id in addresses.items()],
                      m_MainAsset=entry(0), m_RuntimeCompatibility=1, m_AssetBundleName='sample', m_Dependencies=[],
                      m_IsStreamedSceneAssetBundle=False, m_ExplicitDataLayout=0, m_PathFlags=7, m_SceneHashes=[])),
        (2, 1, dict(m_Component=[dict(component=_pointer(3))], m_Layer=0, m_Name='Sample', m_Tag=0, m_IsActive=True)),
        (3, 4, dict(m_GameObject=_pointer(2), m_LocalRotation=dict(x=0.0, y=0.0, z=0.0, w=1.0), m_LocalPosition=POSITION,
                    m_LocalScale=dict(x=1.0, y=1.0, z=1.0), m_ConstrainProportionsScale=False, m_Children=[],
                    m_Father=_pointer(0))),
        (4, 28, dict(m_Name='Coin', m_ForcedFallbackFormat=4, m_DownscaleFallback=False, m_IsAlphaChannelOptional=False,
                     m_Width=8, m_Height=8, m_CompleteImageSize=len(texture), m_MipsStripped=0, m_TextureFormat=48,
                     m_MipCount=1, m_IsReadable=False, m_IsPreProcessed=False, m_IgnoreMasterTextureLimit=False,
                     m_StreamingMipmaps=False, m_StreamingMipmapsPriority=0, m_ImageCount=1, m_TextureDimension=2,
                     m_TextureSettings=dict(m_FilterMode=1, m_Aniso=1, m_MipBias=0.0, m_WrapU=1, m_WrapV=1, m_WrapW=1),
                     m_LightmapFormat=0, m_ColorSpace=1, m_PlatformBlob=[], m_StreamData=dict(offset=0, size=0, path=''),
                     **{'image data': texture})),
        (5, 49, dict(m_Name='PriceTable', m_Script=json.dumps(TABLE))),
        (6, 83, dict(m_Name='Tone', m_LoadType=0, m_Channels=1, m_Frequency=RATE, m_BitsPerSample=16,
                     m_Length=len(TONE) / 2 / RATE, m_IsTrackerFormat=False, m_Ambisonic=False, m_SubsoundIndex=0,
                     m_PreloadAudioData=True, m_LoadInBackground=False, m_Legacy3D=True, m_CompressionFormat=0,
                     m_Resource=dict(m_Source=resource, m_Offset=0, m_Size=sound_bytes))),
    ]


def _serialized(objects):
    """A little-endian SerializedFile of format 22 with type trees."""
    from UnityPy.files.SerializedFile import SerializedFile  # noqa: F401 -- completes UnityPy's circular imports
    from UnityPy.helpers.Tpk import get_typetree_node
    from UnityPy.helpers.TypeTreeHelper import write_typetree
    from UnityPy.streams import EndianBinaryWriter

    meta = bytearray(UNITY_VERSION.encode() + b'\0' + struct.pack('<i?i', 13, True, len(objects)))
    data, table = bytearray(), []
    for index, (path_id, class_id, value) in enumerate(objects):
        node = get_typetree_node(class_id, (2021, 3, 30, 1))
        for item in node.traverse():  # the type database leaves these two out
            item.m_TypeFlags, item.m_RefTypeHash = int(item.m_Type in ('Array', 'TypelessData')), 0
        tree, body = EndianBinaryWriter(endian='<'), EndianBinaryWriter(endian='<')
        node.dump_blob(tree, 22)
        meta += struct.pack('<i?h16s', class_id, False, -1, bytes(16)) + tree.bytes + struct.pack('<i', 0)
        write_typetree(value, node, body)
        data += bytes(-len(data) % 8)
        table.append((path_id, len(data), len(body.bytes), index))
        data += body.bytes
    meta += struct.pack('<i', len(table))
    for row in table:
        meta += bytes(-(48 + len(meta)) % 4) + struct.pack('<qqIi', *row)
    meta += struct.pack('<iii', 0, 0, 0) + b'\0'  # scripts, externals, reference types, user information
    offset = (48 + len(meta) + 15) // 16 * 16
    header = struct.pack('>4I4xIqqq', 0, 0, 22, 0, len(meta), offset + len(data), offset, 0)
    return (header + meta).ljust(offset, b'\0') + data


def unity_bundle(destination):
    """Uncompressed UnityFS file with a Prefab, an ASTC texture, a JSON table and a sound."""
    name, sound = 'CAB-00000000000000000000000000000001', sound_bank()
    files = [(name, 4, _serialized(_objects(f'archive:/{name}/{name}.resource', len(sound)))), (name + '.resource', 0, sound)]
    content = b''.join(data for _, _, data in files)
    info = bytes(16) + struct.pack('>iIIHi', 1, len(content), len(content), 0, len(files))
    start = 0
    for file, flags, data in files:
        info += struct.pack('>qqI', start, len(data), flags) + file.encode() + b'\0'
        start += len(data)
    head = b'UnityFS\0' + struct.pack('>I', 8) + b'5.x.x\0' + UNITY_VERSION.encode() + b'\0'
    size = (len(head) + 20 + 15) // 16 * 16 + len(info) + len(content)
    head += struct.pack('>qIII', size, len(info), len(info), 0x40)
    Path(destination).write_bytes(head.ljust((len(head) + 15) // 16 * 16, b'\0') + info + content)
