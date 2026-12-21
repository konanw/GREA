"""Self-made package samples for the analysis tests. Every byte is generated here; names are invented.

The writers produce the smallest valid forms of the formats the analysis reads: binary Android XML, DEX, a PKCS#7
certificate block, a resource table, Unity serialized files, UnityFS containers, IL2CPP metadata, a .NET assembly
and wxapkg packages. Public SDK package prefixes appear only as class names, the way a real package carries them.
"""

import hashlib
import io
import json
import shutil
import struct
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SHOP = ROOT / "examples" / "cocos-shop"

# -- Android --------------------------------------------------------------------------------------------------------

IDS = {"versionCode": 0x0101021B, "versionName": 0x0101021C, "minSdkVersion": 0x0101020C,
       "targetSdkVersion": 0x01010270, "name": 0x01010003, "screenOrientation": 0x0101001E, "value": 0x01010024}


def _pool(strings):
    offsets, data = [], b""
    for text in strings:
        offsets.append(len(data))
        raw = text.encode("utf-16-le")
        data += struct.pack("<H", len(text)) + raw + b"\0\0"
    data += b"\0" * (-len(data) % 4)
    header = 28
    start = header + 4 * len(offsets)
    body = struct.pack(f"<{len(offsets)}I", *offsets) + data
    return struct.pack("<HHIIIIII", 0x0001, header, header + len(body), len(strings), 0, 0, start, 0) + body


def axml(elements):
    """Binary XML from [(depth, tag, {attribute: value})] in document order; ints are typed, strings raw."""
    attributes = list(dict.fromkeys(name for _, _, attrs in elements for name in attrs))
    strings = attributes + ["http://schemas.android.com/apk/res/android", "android"]
    for _, tag, attrs in elements:
        for value in [tag, *[v for v in attrs.values() if isinstance(v, str)]]:
            if value not in strings:
                strings.append(value)
    index = {text: i for i, text in enumerate(strings)}
    resource_map = struct.pack(f"<{len(attributes)}I", *[IDS.get(name, 0) for name in attributes])
    chunks = [_pool(strings), struct.pack("<HHI", 0x0180, 8, 8 + len(resource_map)) + resource_map]
    ns = index["http://schemas.android.com/apk/res/android"]
    stack = []
    for depth, tag, attrs in elements:
        while len(stack) > depth:
            chunks.append(struct.pack("<HHIIIII", 0x0103, 16, 24, 0, 0xFFFFFFFF, 0xFFFFFFFF, index[stack.pop()]))
        body = struct.pack("<IIHHHHHH", 0xFFFFFFFF, index[tag], 20, 20, len(attrs), 0, 0, 0)
        for name, value in attrs.items():
            if isinstance(value, bool):
                raw, kind, data = 0xFFFFFFFF, 0x12, int(value)
            elif isinstance(value, int):
                raw, kind, data = 0xFFFFFFFF, 0x10, value
            else:
                raw, kind, data = index[value], 0x03, index[value]
            body += struct.pack("<IIIHBBI", ns, index[name], raw, 8, 0, kind, data)
        chunks.append(struct.pack("<HHIII", 0x0102, 16, 16 + len(body), 0, 0xFFFFFFFF) + body)
        stack.append(tag)
    while stack:
        chunks.append(struct.pack("<HHIIIII", 0x0103, 16, 24, 0, 0xFFFFFFFF, 0xFFFFFFFF, index[stack.pop()]))
    data = b"".join(chunks)
    return struct.pack("<HHI", 0x0003, 8, 8 + len(data)) + data


def manifest(package, *, permissions=(), meta=(), components=(), version=(3, "1.2.0"), sdk=(24, 34), orientations=()):
    rows = [(0, "manifest", {"package": package, "versionCode": version[0], "versionName": version[1]}),
            (1, "uses-sdk", {"minSdkVersion": sdk[0], "targetSdkVersion": sdk[1]})]
    rows += [(1, "uses-permission", {"name": name}) for name in permissions]
    rows.append((1, "application", {}))
    rows.append((2, "activity", {"name": "org.example.MainActivity", "screenOrientation": 1}))
    rows.append((3, "intent-filter", {}))
    rows.append((4, "category", {"name": "android.intent.category.LAUNCHER"}))
    rows += [(2, kind, {"name": name}) for kind, name in components]
    rows += [(2, "activity", {"name": f"org.example.Other{value}", "screenOrientation": value}) for value in orientations]
    rows += [(2, "meta-data", {"name": name, "value": "x"}) for name in meta]
    return axml(rows)


def dex(classes):
    """A DEX file that defines ``len(classes)`` classes and refers to them by name."""
    descriptors = sorted("L" + name.replace(".", "/") + ";" for name in classes)
    header_size, ids = 0x70, len(descriptors)
    string_ids = header_size
    type_ids = string_ids + 4 * ids
    data_at = type_ids + 4 * ids
    data, offsets = b"", []
    for text in descriptors:
        offsets.append(data_at + len(data))
        raw = text.encode()
        data += bytes([len(raw)]) + raw + b"\0"
    header = bytearray(header_size)
    header[:8] = b"dex\n035\0"
    struct.pack_into("<IIII", header, 0x38, ids, string_ids, ids, type_ids)
    struct.pack_into("<II", header, 0x60, ids, 0)
    return bytes(header) + struct.pack(f"<{ids}I", *offsets) + struct.pack(f"<{ids}I", *range(ids)) + data


def _der(tag, body):
    length = len(body)
    if length < 128:
        return bytes([tag, length]) + body
    raw = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([tag, 0x80 | len(raw)]) + raw + body


def certificate(seed):
    """An invented certificate-shaped DER value; only its digest matters to the analysis."""
    return _der(0x30, _der(0x30, _der(0x02, b"\x01") + _der(0x0C, seed.encode())) + _der(0x03, b"\0" + bytes(64)))


def pkcs7(cert):
    signed = _der(0x30, _der(0x02, b"\x01") + _der(0x31, b"") + _der(0x30, _der(0x06, b"\x2a\x86\x48\x86\xf7\x0d\x01\x07\x01"))
                  + _der(0xA0, cert) + _der(0x31, b""))
    return _der(0x30, _der(0x06, b"\x2a\x86\x48\x86\xf7\x0d\x01\x07\x02") + _der(0xA0, signed))


def resource_table(locales):
    """A resource table with one type chunk per locale (``en``, ``zh-CN``)."""
    types = b""
    for locale in ["", *locales]:
        language, _, country = locale.partition("-")
        config = struct.pack("<IHH2s2s", 64, 0, 0, language.encode().ljust(2, b"\0"), country.encode().ljust(2, b"\0"))
        config += bytes(64 - len(config))
        header = 20 + len(config)
        types += struct.pack("<HHIBBHII", 0x0201, header, header, 1, 0, 0, 0, header) + config
    name = "org.example".encode("utf-16-le").ljust(256, b"\0")
    package_header = 288
    package = struct.pack("<HHII", 0x0200, package_header, package_header + len(types), 0x7F) + name + bytes(package_header - 12 - 256)
    pool = _pool([])
    body = pool + package + types
    return struct.pack("<HHII", 0x0002, 12, 12 + len(body), 1) + body


def apk(path, members, *, cert_seed="sample"):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
        archive.writestr("META-INF/CERT.RSA", pkcs7(certificate(cert_seed)))
    return path


def elf(name):
    return b"\x7fELF\x02\x01\x01" + bytes(9) + name.encode() + bytes(64)


# -- Unity ----------------------------------------------------------------------------------------------------------


def unity_string(text):
    raw = text.encode()
    return struct.pack("<i", len(raw)) + raw + b"\0" * (-len(raw) % 4)


def mono_script(class_name, namespace="", assembly="Assembly-CSharp"):
    return (unity_string(class_name) + struct.pack("<i", 0) + bytes(16) + unity_string(class_name)
            + unity_string(namespace) + unity_string(assembly + ".dll"))


def asset_bundle(paths):
    body = unity_string("sample") + struct.pack("<i", 0) + struct.pack("<i", len(paths))
    for path, path_id in paths:
        body += unity_string(path) + struct.pack("<iiiq", 0, 0, 0, path_id)
    return body


def resource_manager(paths):
    body = struct.pack("<i", len(paths))
    for path, file_index, path_id in paths:
        body += unity_string(path) + struct.pack("<iq", file_index, path_id)
    return body


def serialized(objects, *, version=22, unity="2022.3.0f1", type_tree=False, scripts=(), externals=(), platform=13):
    """A serialized file. ``objects``: [(pathID, classID, data, scriptIndex)]."""
    classes = []
    for _, class_id, _, script in objects:
        if (class_id, script) not in classes:
            classes.append((class_id, script))
    meta = io.BytesIO()
    meta.write(unity.encode() + b"\0" + struct.pack("<iB", platform, int(type_tree)) + struct.pack("<i", len(classes)))
    for class_id, script in classes:
        meta.write(struct.pack("<iBh", class_id, 0, script))
        if class_id == 114:
            meta.write(bytes(16))
        meta.write(bytes(16))
        if type_tree:
            if version >= 23:
                tree = b"mhtt" + struct.pack("<I", 23) + bytes(24)
                meta.write(bytes(16) + struct.pack("<I", len(tree)) + tree)
            else:
                meta.write(struct.pack("<ii", 1, 0) + bytes(32))
            meta.write(struct.pack("<i", 0))
    blobs, offset = [], 0
    for _, _, data, _ in objects:
        blobs.append((offset, data))
        offset += len(data) + (-len(data) % 8)

    def align():
        position = 48 + meta.tell()
        meta.write(b"\0" * (-position % 4))
    meta.write(struct.pack("<i", len(objects)))
    for (path_id, class_id, data, script), (start, _) in zip(objects, blobs):
        align()
        meta.write(struct.pack("<qqIi", path_id, start, len(data), classes.index((class_id, script))))
    meta.write(struct.pack("<i", len(scripts)))
    for file_index, path_id in scripts:
        meta.write(struct.pack("<i", file_index))
        align()
        meta.write(struct.pack("<q", path_id))
    meta.write(struct.pack("<i", len(externals)))
    for name in externals:
        meta.write(b"\0" + bytes(16) + struct.pack("<i", 0) + name.encode() + b"\0")
    meta.write(struct.pack("<i", 0) + b"\0")
    metadata = meta.getvalue()
    data_offset = (48 + len(metadata) + 15) // 16 * 16
    body = bytearray()
    for start, data in blobs:
        body += b"\0" * (start - len(body)) + data
    size = data_offset + len(body)
    header = struct.pack(">IIII", 0, 0, version, 0) + b"\0\0\0\0" + struct.pack(">Iqqq", len(metadata), size, data_offset, 0)
    return header + metadata + b"\0" * (data_offset - 48 - len(metadata)) + bytes(body)


def lz4_literals(data):
    """An LZ4 block that holds ``data`` as literals only, which every LZ4 reader accepts."""
    count = len(data)
    token = bytes([min(count, 15) << 4])
    extra = b""
    if count >= 15:
        rest = count - 15
        extra = b"\xff" * (rest // 255) + bytes([rest % 255])
    return token + extra + data


def unityfs(nodes, *, unity="2022.3.0f1", compression=2, at_end=False):
    """A UnityFS container of ``nodes`` [(path, data, flags)], one block per node; ``at_end`` puts the block info last,
    as Player data (data.unity3d) does."""
    blocks, data, table = [], b"", []
    offset = 0
    for path, blob, flags in nodes:
        packed = lz4_literals(blob) if compression else blob
        blocks.append(struct.pack(">IIH", len(blob), len(packed), compression))
        data += packed
        table.append(struct.pack(">qqI", offset, len(blob), flags) + path.encode() + b"\0")
        offset += len(blob)
    info = bytes(16) + struct.pack(">i", len(blocks)) + b"".join(blocks) + struct.pack(">i", len(table)) + b"".join(table)
    head = b"UnityFS\0" + struct.pack(">I", 8) + b"5.x.x\0" + unity.encode() + b"\0"
    size_at = len(head)
    head += struct.pack(">qIII", 0, len(info), len(info), 0xC0 if at_end else 0x40)
    head += b"\0" * (-len(head) % 16)
    whole = head + (data + info if at_end else info + data)
    return whole[:size_at] + struct.pack(">q", len(whole)) + whole[size_at + 8:]


def web_data(files, *, signature=b"UnityWebData1.0\0"):
    """A WebGL data file of ``files`` {name: bytes}."""
    head = len(signature) + 4 + sum(12 + len(name.encode()) for name in files)
    table, body = signature + struct.pack("<I", head), b""
    for name, blob in files.items():
        table += struct.pack("<III", head + len(body), len(blob), len(name.encode())) + name.encode()
        body += blob
    return table + body


def unity_minigame(folder, *, unity="2022.3.16f1", signature=b"UnityWebData1.0\0", damaged=False):
    """A folder as a mini game caches it: the Player data in a WebGL data file, and one bundle beside it."""
    folder.mkdir(parents=True)
    level = serialized([(1, 1, b"\0" * 16, -1)], unity=unity, platform=20)
    shared = serialized([(1, 28, b"\1" * 40, -1)], unity=unity, platform=20)
    builtin = serialized([(1, 28, b"\1" * 40, -1)], unity="2022.3.15f1", platform=20)
    player = unityfs([("level0", level, 4), ("sharedassets0.assets", shared, 4), ("Resources/unity_default_resources", builtin, 4)],
                     unity=unity, at_end=True)
    if damaged:
        player = player[:-8]
    (folder / "0123.webgl.data.unityweb.bin").write_bytes(web_data(
        {"data.unity3d": player, "Resources/unity default resources": builtin}, signature=signature))
    prefab = serialized([(1, 142, asset_bundle([("1f", 2)]), -1), (2, 1, b"\0" * 8, -1)], unity="0.0.0", platform=20)
    (folder / "ui.bundle").write_bytes(unityfs([("CAB-ui", prefab, 4)], unity="0.0.0"))
    return folder


def metadata_v29(names, *, types=3, methods=5, literals=4, data=b"", strings_of=(), packed=False):
    """``packed``: version 32, whose rows are 29 bytes for a method and 68 for a type."""
    strings = b"\0".join(name.encode() for name in names) + b"\0"
    tables = [b""] * 31
    tables[0] = bytes(8 * literals)
    tables[1] = data  # string literal data, stored without separators
    if strings_of:
        blobs = [text.encode() for text in strings_of]
        tables[0] = b"".join(struct.pack("<II", len(blob), sum(map(len, blobs[:index]))) for index, blob in enumerate(blobs))
        tables[1] = b"".join(blobs)
    tables[2] = strings
    tables[5] = b"".join(struct.pack("<IiiiiIHHHH", 0, 0, 0, 0, -1, 0x06000001 + i, 0, 0, 0, 0) for i in range(methods))
    tables[19] = b"".join(bytes(84) + struct.pack("<I", 0x02000001 + i) for i in range(types))
    if packed:
        tables[5] = b"".join(bytes(18) + struct.pack("<I", 0x06000001 + i) + bytes(7) for i in range(methods))
        tables[19] = b"".join(bytes(64) + struct.pack("<I", 0x02000001 + i) for i in range(types))
    tables[20] = bytes(40)
    tables[21] = bytes(64)
    at, header, body = 8 + 31 * 8, b"", b""
    for table in tables:
        header += struct.pack("<II", at + len(body), len(table))
        body += table
    return struct.pack("<Ii", 0xFAB11BAF, 32 if packed else 29) + header + body


def metadata_counted(names, *, types=7, methods=11, literals=2, version=108):
    """The counted layout of newer metadata: (offset, size, count) per table."""
    strings = b"\0".join(name.encode() for name in names) + b"\0"
    tables = [(bytes(4 * literals), literals)] + [(b"", 0)] * 40
    tables[2] = (strings, len(names))
    places = (6, 20, 24) if version >= 112 else (5, 19, 22)  # version 112 put a table before the methods and one before the images
    for place, size, count in zip(places, (28, 61, 68), (methods, types, 2), strict=True):
        tables[place] = (bytes(size * count), count)
    at, header, body = 8 + 41 * 12, b"", b""
    for table, count in tables:
        header += struct.pack("<III", at + len(body), len(table), count)
        body += table
    return struct.pack("<Ii", 0xFAB11BAF, version) + header + body


def dotnet(types, methods, names):
    """A minimal managed DLL whose metadata tables declare ``types`` TypeDef and ``methods`` MethodDef rows."""
    strings = b"\0" + b"\0".join(name.encode() for name in names) + b"\0"
    strings += b"\0" * (-len(strings) % 4)
    tables = struct.pack("<IBBBBQQ", 0, 2, 0, 0, 1, (1 << 2) | (1 << 6), 0) + struct.pack("<II", types, methods)
    tables += b"\0" * (-len(tables) % 4)
    version = b"v4.0.30319\0\0"
    streams = [(b"#~\0\0", tables), (b"#Strings\0\0\0\0", strings)]
    header_size = 16 + len(version) + 4 + sum(8 + len(name) for name, _ in streams)
    root = b"BSJB" + struct.pack("<HHII", 1, 1, 0, len(version)) + version + struct.pack("<HH", 0, len(streams))
    offset, blobs = header_size, b""
    for name, blob in streams:
        root += struct.pack("<II", offset, len(blob)) + name
        offset += len(blob)
        blobs += blob
    metadata = root + blobs
    section_rva, section_raw = 0x2000, 0x200
    cli = struct.pack("<IHHII", 72, 2, 5, section_rva + 72, len(metadata)) + bytes(72 - 16)
    section = cli + metadata
    pe_at = 0x80
    dos = b"MZ" + bytes(0x3A) + struct.pack("<I", pe_at) + bytes(pe_at - 0x40)
    optional = bytearray(224)
    struct.pack_into("<H", optional, 0, 0x10B)
    struct.pack_into("<II", optional, 96 + 14 * 8, section_rva, 72)
    coff = b"PE\0\0" + struct.pack("<HHIIIHH", 0x14C, 1, 0, 0, 0, 224, 0x2102)
    table = b".text\0\0\0" + struct.pack("<IIIIIIHHI", len(section), section_rva, len(section), section_raw, 0, 0, 0, 0, 0x60000020)
    head = dos + coff + bytes(optional) + table
    return head + bytes(section_raw - len(head)) + section


# -- whole packages -------------------------------------------------------------------------------------------------


def unity_apk(path):
    """An IL2CPP Unity APK with player data, a split file, an Addressables bundle and SDK class names."""
    texture, clip, script = 2, 3, 4
    shared = serialized([(1, 1, b"\0" * 16, -1), (texture, 28, b"\1" * 40, -1), (5, 28, b"\2" * 24, -1),
                         (clip, 83, b"\3" * 30, -1), (script, 115, mono_script("SkeletonDataAsset", "Spine.Unity", "spine-unity"), -1),
                         (6, 114, b"\0" * 12, 0), (7, 21, b"\0" * 8, -1), (8, 49, b"{}", -1)],
                        scripts=[(0, script)])
    level = serialized([(1, 1, b"\0" * 16, -1), (2, 4, b"\0" * 40, -1)], externals=["sharedassets0.assets"])
    managers = serialized([(1, 147, resource_manager([("ui/panel", 1, 1), ("data/table", 1, 8)]), -1),
                           (2, 129, b"\0" * 64, -1)], externals=["sharedassets0.assets"])
    builtin = serialized([(1, 48, b"\0" * 10, -1)])
    bundle_file = serialized([(1, 142, asset_bundle([("assets/game/hero.prefab", 2), ("assets/game/arena.unity", 3)]), -1),
                              (2, 1, b"\0" * 8, -1), (3, 43, b"\0" * 32, -1), (4, 74, b"\0" * 20, -1),
                              (5, 198, b"\0" * 8, -1)],
                             version=23, unity="6000.7.1f1", type_tree=True)
    bundle = unityfs([("CAB-sample", bundle_file, 4), ("CAB-sample.resS", b"\x09" * 100, 0)], unity="6000.7.1f1")
    names = ["Assembly-CSharp", "TMPro", "DG.Tweening", "Google.Protobuf", "LoginReq", "LoginResp", "HeroNtf",
             "UnityEngine.AddressableAssets", "SampleGame", "Mirror"]     # The last one is a value of TextureWrapMode, not the library.
    data = "assets/bin/Data/"
    members = {
        "AndroidManifest.xml": manifest("org.example.unitysample", permissions=["android.permission.INTERNET"],
                                        meta=["com.google.android.gms.ads.APPLICATION_ID"]),
        "classes.dex": dex(["com.google.android.gms.ads.MobileAds", "com.unity3d.player.UnityPlayerActivity",
                            "org.example.unitysample.a", "org.example.unitysample.b"]),
        "resources.arsc": resource_table(["en", "zh-CN"]),
        "lib/arm64-v8a/libunity.so": elf("libunity"), "lib/arm64-v8a/libil2cpp.so": elf("libil2cpp"),
        "lib/arm64-v8a/libmain.so": elf("libmain"),
        data + "Managed/Metadata/global-metadata.dat": metadata_v29(names),
        data + "level0": level, data + "level1": level,
        data + "sharedassets0.assets": shared,
        data + "globalgamemanagers.split0": managers[:100], data + "globalgamemanagers.split1": managers[100:],
        data + "Resources/unity default resources": builtin,
        data + "boot.config": b"gfx-threading-mode=1\n",
        "assets/aa/catalog.json": b'{"m_LocatorId":"AddressablesMainContentCatalog"}',
        "assets/aa/Android/game_assets.bundle": bundle,
        "res/mipmap-xhdpi/app_icon.png": _png(),
    }
    return apk(path, members)


def _png():
    from PIL import Image

    stream = io.BytesIO()
    Image.new("RGBA", (8, 8), (40, 120, 220, 255)).save(stream, "PNG")
    return stream.getvalue()


def shop_members(prefix):
    return {prefix + path.relative_to(SHOP).as_posix(): path.read_bytes() for path in sorted(SHOP.rglob("*")) if path.is_file()}


def cocos_apk(path):
    members = {"AndroidManifest.xml": manifest("org.example.cocosshop", permissions=["android.permission.INTERNET",
                                                                                     "android.permission.VIBRATE"]),
               "classes.dex": dex(["org.cocos2dx.lib.Cocos2dxActivity", "com.umeng.analytics.MobclickAgent"]),
               "lib/armeabi-v7a/libcocos2djs.so": elf("libcocos2djs"),
               "assets/main.js": b"window.boot = function () { cc.game.run(); };\n"}
    members.update(shop_members("assets/assets/shop/"))
    return apk(path, members, cert_seed="cocos")


def wxapkg(path, members):
    entries = sorted(members.items())
    index = struct.pack(">I", len(entries))
    names = [("/" + name).encode() for name, _ in entries]
    index_size = 4 + sum(4 + len(name) + 8 for name in names)
    offset = 18 + index_size - 4
    body = b""
    for name, (_, data) in zip(names, entries):
        index += struct.pack(">I", len(name)) + name + struct.pack(">II", offset + len(body), len(data))
        body += data
    header = b"\xbe" + struct.pack(">III", 0, index_size, len(body)) + b"\xed"
    Path(path).write_bytes(header + index + body)
    return Path(path)


def cocos3_minigame(path):
    prefab = [{"__type__": "cc.Prefab", "data": {"__id__": 1}},
              {"__type__": "cc.Node", "_name": "Root", "_components": [{"__id__": 2}]},
              {"__type__": "cc.Label", "_string": "Start", "node": {"__id__": 1}}]
    config = {"importBase": "import", "nativeBase": "native", "name": "main", "uuids": ["a0000000-0000-4000-8000-000000000001"],
              "paths": {"0": ["ui/start", 0]}, "types": ["cc.Prefab"], "scenes": {"db://assets/main.scene": 0}, "packs": {},
              "versions": {"import": [], "native": []}, "redirect": [], "deps": []}
    members = {"game.json": json.dumps({"deviceOrientation": "portrait", "subpackages": [{"name": "main", "root": "assets/main"}]}).encode(),
               "game.js": b"wx.login({}); var ad = wx.createRewardedVideoAd({adUnitId: 'x'});\n",
               "src/settings.json": json.dumps({"CocosEngine": "3.8.7", "engine": {"debug": False}}).encode(),
               "cocos-js/cc.js": b"System.register([], function () { return {}; });\n",
               "assets/main/config.json": json.dumps(config).encode(),
               "assets/main/import/a0/a0000000-0000-4000-8000-000000000001.json": json.dumps(prefab).encode(),
               "assets/resources/i18n/en.json": b'{"start":"Start"}', "assets/resources/i18n/zh.json": b'{"start":"x"}'}
    return wxapkg(path, members)


def remote_minigame(folder):
    """A folder of mini-game packages as a client caches them: a plain main package, a plain code subpackage and an
    encrypted subpackage. The Creator settings name remote bundles that are not in any package."""
    folder.mkdir(parents=True)
    wxapkg(folder / "main.wxapkg", {"app-config.json": json.dumps({"deviceOrientation": "portrait",
                                                                   "subPackages": [{"root": "/src/", "name": "src"}]}).encode(),
                                    "game.js": b"require('./src/game.js');\n"})
    settings = {"CocosEngine": "3.4.1", "platform": "wechatgame", "designResolution": {"width": 720, "height": 1280, "policy": 4},
                "server": "https://cdn.example.org/sample/versions/1.0.3/", "remoteBundles": ["main", "resources"],
                "bundleVers": {"main": "a1b2c", "resources": "d4e5f"}, "subpackages": []}
    wxapkg(folder / "_src_.wxapkg", {"src/settings.json": json.dumps(settings).encode(),
                                     "src/game.js": b"var ad = wx.createRewardedVideoAd({});\n"})
    (folder / "_extra_.wxapkg").write_bytes(b"V1MMWX" + bytes(64))
    return folder


CONFIGS = ("item_cfg", "hero_cfg", "shop_cfg", "mail_cfg", "server_cfg")
GAME_CLASSES = ("MonthlyCardView", "ArenaBattleView", "wishrecruitpop", "TalentTreeView", "BaseView", "zzqxpanel", "zzqxitem")


def creator3_code():
    """A Creator 3 game script file: one chunk per class, a network library and an SDK module, as published."""
    chunks = []
    for index, name in enumerate(GAME_CLASSES):
        call = "this.sendNet(10001,{id:1});t.regNet(10002,this.onLogin);" if index == 0 else (
            "this.sendNet(10003,{});wx.requestMidasPayment({});" if index == 1 else "")
        chunks.append(f'System.register("chunks:///_virtual/{name}.ts",["cc"],(function(e){{return{{execute:function(){{'
                      f'n._RF.push({{}},"a{index:04d}xxxxxxxxxxxxxxxxx","{name}",void 0);{call}n._RF.pop()}}}}}}));\n')
    network = ('define("src/assets/libs/netcore.js", function(require, module, exports){ var s=new WebSocket(url);'
               's.binaryType="arraybuffer";this._packStream.writeUint32(1);});\n')
    sdk = ('define("wechat_sdk/sdk.js", function(require, module, exports){ wx.login({}); wx.shareAppMessage({});'
           ' function hex_md5(s){return s;} });\n')
    engine = 'define("cocos-js/cc.js", function(require, module, exports){ var w=new WebSocket(u); });\n'
    names = ",".join(f'"{name}"' for name in CONFIGS)
    chunks.append(f'System.register("chunks:///_virtual/cfgconst.ts",["cc"],(function(e){{return{{execute:function(){{'
                  f'n._RF.push({{}},"c0000xxxxxxxxxxxxxxxxx","cfgconst",void 0);e("ALL_CFG",[{names}]);'
                  f'var u=base+"versions/"+v+"/config/"+name+".bin?v="+v;n._RF.pop()}}}}}}));\n')
    return (engine + network + sdk + 'define("src/chunks/bundle.js", function(require, module, exports){\n'
            + "".join(chunks) + "});\n").encode()


def creator3_config(paths, scenes=()):
    """A Creator 3 release bundle config whose assets are [(path, type)]."""
    types = sorted({kind for _, kind in paths})
    uuids = [f"b{index:04d}0000-0000-4000-8000-000000000000" for index in range(len(paths) + len(scenes))]
    return json.dumps({"importBase": "import", "nativeBase": "native", "name": "x", "deps": [], "uuids": uuids,
                       "paths": {str(i): [path, types.index(kind)] for i, (path, kind) in enumerate(paths)},
                       "scenes": {name: len(paths) + i for i, name in enumerate(scenes)}, "packs": {},
                       "versions": {"import": [], "native": [0, "abcde"]}, "redirect": [], "debug": False,
                       "types": types, "extensionMap": {}}).encode()


def remote_cache(folder, server):
    """A WeChat file cache: cacheList.json maps the URLs of downloaded files to the files kept beside it."""
    entries = {}
    files = {f"{server}remote/main/config.a1b2c.json": creator3_config(
                 [("ui/shop", "cc.Prefab"), ("ui/hero", "cc.Prefab"), ("ui/icon/spriteFrame", "cc.SpriteFrame"),
                  ("ui/icon", "cc.ImageAsset"), ("spine/hero", "sp.SkeletonData"), ("bgm", "cc.AudioClip"),
                  ("config/server_cfg", "cc.BufferAsset"), ("proto/net_protocol", "cc.BufferAsset"), ("text/terms", "cc.JsonAsset")],
                 scenes=("db://assets/main.scene",)),
             server.replace("1.0.3", "1.0.2") + "remote/main/config.99999.json": creator3_config([("old", "cc.Prefab")]),
             f"{server}remote/main/native/ab/abc.mp3": b"ID3" + bytes(100),
             f"{server}remote/main/native/b0/b00070000-0000-4000-8000-000000000000.abcde.bin": bytes(range(256)) * 4}
    folder.mkdir(parents=True)
    for index, (url, data) in enumerate(files.items()):
        name = f"main/{1000 + index}.bin"
        (folder / name).parent.mkdir(exist_ok=True)
        (folder / name).write_bytes(data)
        entries[url] = {"bundle": "main", "url": "wxfile://usr/gamecaches/" + name}
    (folder / "cacheList.json").write_text(json.dumps({"files": entries, "version": "1.0"}), encoding="utf-8")
    return folder


def config_index(folder, server):
    """A JSON index of downloaded runtime configs: two of the declared five, one JSON and one encoded."""
    folder.mkdir(parents=True)
    (folder / "item_cfg.bin").write_bytes(json.dumps({"1": {"name": "Sample"}}).encode())
    (folder / "hero_cfg.bin").write_bytes(bytes(range(256)) * 8)
    rows = [dict(url=f"{server}config/{name}.bin?v=1", path=f"{name}.bin") for name in ("item_cfg", "hero_cfg")]
    (folder / "url-map.json").write_text(json.dumps({"files": rows}), encoding="utf-8")
    return folder


def cocos2_minigame(path):
    members = {"game.json": b'{"deviceOrientation":"landscape"}', "game.js": b"require('cocos2d-js-min.js');\n",
               "cocos2d-js-min.js": b"/* engine stub */\n"}
    members.update(shop_members("assets/shop/"))
    return wxapkg(path, members)


def engine_folder(root, engine):
    root.mkdir(parents=True)
    if engine == "laya":
        (root / "libs").mkdir()
        (root / "libs/laya.core.js").write_text('/* LayaAir version 2.13.1 */ var Laya = {};\n', encoding="utf-8")
    else:
        (root / "egret.min.js").write_text('/* egret engine version 5.4.1 */ var egret = {};\n', encoding="utf-8")
    (root / "resource").mkdir()
    (root / "resource/hero.png").write_bytes(_png())
    (root / "resource/theme.mp3").write_bytes(b"ID3" + bytes(20))
    return root


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def copy(source, target):
    shutil.copytree(source, target)
    return target


# -- animated previews ------------------------------------------------------------------------------------------------

ANIMATIONS_EDITOR = """
import json, os, sys
from PIL import Image, ImageDraw
args = sys.argv
spec = json.load(open(args[args.index("-greaAnalyzeSpec") + 1], encoding="utf-8"))
project = args[args.index("-projectPath") + 1]
assert os.path.isfile(os.path.join(project, "Assets/GreaAnalyze/Editor/GreaAnalyzeAnimations.cs"))
for number, item in enumerate(spec["items"]):
    row = dict(id=item["id"], status="ok", error="", animations=[], played=[], durations=[], frames=0, bones=0, slots=0, seconds=0)
    if item["kind"] == "spine":
        data = json.load(open(os.path.join(project, item["skeleton"]), encoding="utf-8"))
        row["animations"] = row["played"] = list(data["animations"])
        assert all(os.path.isfile(path) for path in item["textures"])
    folder = os.path.join(spec["output"], "frames", item["id"])
    os.makedirs(folder)
    ground = tuple(round(value * 255) for value in spec["background"])
    for frame in range(12):
        image = Image.new("RGB", (spec["size"], spec["size"]), ground)
        if frame > 1 and "still" not in item.get("path", "") and "still" not in str(row["animations"]):
            ImageDraw.Draw(image).ellipse((100 + frame * 10, 200, 260 + frame * 10, 360), fill=(240, 120, 40))
        image.save(os.path.join(folder, "%03d.png" % frame))
    row.update(frames=12, seconds=1.0)
    with open(os.path.join(spec["output"], "animations.jsonl"), "a", encoding="utf-8") as out:
        out.write(json.dumps(row) + "\\n")
"""


def animations_editor(folder):
    """A stand-in for Unity that draws a moving ball for every animation it is asked to play."""
    import sys

    path = Path(folder) / "FakeUnity"
    path.write_text("#!" + sys.executable + "\n" + ANIMATIONS_EDITOR, encoding="utf-8")
    path.chmod(0o755)
    return path


def animated_project(root, runtime="4.2.10"):
    """A Unity project with a Spine runtime package (its manifest only) and one Prefab with a ParticleSystem."""
    (root / "Assets/Effects").mkdir(parents=True)
    (root / "Assets/Effects/Spark.prefab").write_text("%YAML 1.1\n--- !u!198 &1\nParticleSystem:\n  lengthInSec: 1\n", encoding="utf-8")
    (root / "Assets/Plain.prefab").write_text("%YAML 1.1\n--- !u!1 &1\nGameObject:\n", encoding="utf-8")
    package = root / "Packages/com.esotericsoftware.spine.spine-unity"
    package.mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"version": runtime}), encoding="utf-8")
    (root / "Packages/manifest.json").write_text('{"dependencies": {}}', encoding="utf-8")
    return root


def _skeleton(page, *animations):
    """Import file of a Creator Spine asset with JSON data that uses the picture ``page`` as its atlas page."""
    return json.dumps([{"__type__": "sp.SkeletonData", "_name": "s", "_atlasText": "\npage.png\nsize: 8,8\n", "textureNames": ["page.png"],
                        "textures": [{"__uuid__": page + "@6c48a"}],
                        "_skeletonJson": {"skeleton": {"spine": "4.2.22"}, "animations": {name: {} for name in animations}}}]).encode()


# -- gameplay evidence ----------------------------------------------------------------------------------------------


def _picture(size, colour, alpha=255):
    from PIL import Image

    stream = io.BytesIO()
    Image.new("RGBA", size, (*colour, alpha)).save(stream, "PNG")
    return stream.getvalue()


def _label_prefab(*texts):
    document = [{"__type__": "cc.Prefab", "data": {"__id__": 1}}, {"__type__": "cc.Node", "_name": "Root", "_components": []}]
    for text in texts:
        document[1]["_components"].append({"__id__": len(document)})
        document.append({"__type__": "cc.Label", "_string": text, "node": {"__id__": 1}})
    return json.dumps(document).encode()


GAMEPLAY_SERVER = "https://cdn.example.org/sample/versions/2.0.0/"


def gameplay_game(root):
    """A Creator 3 mini game with remote Prefabs that carry interface text, bundle pictures of every art part, a
    declared encoded config and a JSON one, screenshots and one decoded table. Returns (package, remote, screens, configs)."""
    root.mkdir(parents=True)
    folder = root / "packages"
    folder.mkdir()
    settings = {"CocosEngine": "3.4.1", "platform": "wechatgame", "designResolution": {"width": 720, "height": 1280},
                "server": GAMEPLAY_SERVER, "remoteBundles": ["main"], "bundleVers": {"main": "c0ffe"}}
    texts = ('System.register("chunks:///_virtual/ShopView.ts",["cc"],(function(e){return{execute:function(){'
             'n._RF.push({},"d0001xxxxxxxxxxxxxxxxx","ShopView",void 0);var a="首充送豪华礼包",b="购买月卡立得 ¥30",'
             'c="通关第8章开启竞技场",d="\\u89c2\\u770b\\u89c6\\u9891";var s=ConfigMgr.getCfg("hero_cfg");s.star_max;s.star_max;'
             's.break_level;n._RF.pop()}}}));\n')
    code = creator3_code().replace(b'define("src/chunks/bundle.js", function(require, module, exports){\n',
                                   b'define("src/chunks/bundle.js", function(require, module, exports){\n' + texts.encode())
    wxapkg(folder / "main.wxapkg", {"game.json": json.dumps({"deviceOrientation": "portrait"}).encode(),
                                    "game.js": b"require('./src/game.js');\n"})
    wxapkg(folder / "_src_.wxapkg", {"src/settings.json": json.dumps(settings).encode(), "src/game.js": code,
                                     # A bundle inside the package beside the remote one, with a picture of its own.
                                     "assets/local/config.json": json.dumps({
                                         "importBase": "import", "nativeBase": "native", "name": "local", "deps": [],
                                         "uuids": ["b2000000-0000-4000-8000-000000000001"], "paths": {"0": ["icon/local_1", 0]},
                                         "types": ["cc.ImageAsset"], "scenes": {}, "packs": {}, "redirect": [], "debug": False,
                                         "versions": {"import": [], "native": []}}).encode(),
                                     "assets/local/native/b2/b2000000-0000-4000-8000-000000000001.png":
                                         _picture((32, 32), (10, 200, 90))})
    uuids = [f"a1000000-0000-4000-8000-0000000000{index:02d}" for index in range(11)]
    assets = [("ui/shop/shop_view", "cc.Prefab"), ("ui/arena/arena_view", "cc.Prefab"), ("icon/item_1", "cc.ImageAsset"),
              ("hero/hero_1", "cc.ImageAsset"), ("map/bg_1", "cc.ImageAsset"), ("ui/common/btn_ok", "cc.ImageAsset"),
              ("hero/hero_1/spriteFrame", "cc.SpriteFrame"), ("eff/fire/fire_1", "cc.ImageAsset"),
              ("spine/knight/knight", "sp.SkeletonData"), ("spine/boom/boom", "sp.SkeletonData"), ("spine/stone/stone", "sp.SkeletonData")]
    types = sorted({kind for _, kind in assets})
    config = {"importBase": "import", "nativeBase": "native", "name": "main", "deps": [], "uuids": uuids,
              "paths": {str(i): [path, types.index(kind)] for i, (path, kind) in enumerate(assets)}, "scenes": {}, "packs": {},
              "versions": {"import": [], "native": []}, "redirect": [], "debug": False, "types": types, "extensionMap": {}}
    base = GAMEPLAY_SERVER + "remote/main/"
    files = {base + "config.c0ffe.json": json.dumps(config).encode(),
             base + f"import/a1/{uuids[0]}.json": _label_prefab("首充礼包", "¥6 立即购买", "VIP 3 特权"),
             base + f"import/a1/{uuids[1]}.json": _label_prefab("竞技场", "第12章", "挑战次数"),
             base + f"import/a1/{uuids[8]}.json": _skeleton(uuids[3], "idle", "attack"),
             base + f"import/a1/{uuids[9]}.json": _skeleton(uuids[5], "play"),
             base + f"import/a1/{uuids[10]}.json": _skeleton(uuids[5], "still"),
             base + f"native/a1/{uuids[2]}.png": _picture((64, 64), (220, 180, 40), 120),
             base + f"native/a1/{uuids[3]}.png": _picture((512, 768), (120, 60, 160)),
             base + f"native/a1/{uuids[4]}.png": _picture((720, 1280), (30, 50, 90)),
             base + f"native/a1/{uuids[5]}.png": _picture((180, 72), (200, 60, 40)),
             base + f"native/a1/{uuids[7]}.png": _picture((1, 1), (0, 0, 0), 0),
             GAMEPLAY_SERVER + "config/item_cfg.bin?v=1": json.dumps({"1": {"name": "金币", "type": 1}, "2": {"name": "钻石", "type": 2}}).encode(),
             GAMEPLAY_SERVER + "config/hero_cfg.bin?v=1": bytes(range(256)) * 4}
    cache = root / "gamecaches"
    cache.mkdir()
    entries = {}
    for index, (url, data) in enumerate(files.items()):
        name = f"main/{2000 + index}.bin"
        (cache / name).parent.mkdir(exist_ok=True)
        (cache / name).write_bytes(data)
        entries[url] = {"bundle": "main", "url": "wxfile://usr/gamecaches/" + name}
    (cache / "cacheList.json").write_text(json.dumps({"files": entries, "version": "1.0"}), encoding="utf-8")
    screens = root / "screens"
    screens.mkdir()
    for index, colour in enumerate(((20, 24, 40), (60, 30, 30))):
        (screens / f"{index}.png").write_bytes(_picture((75, 133), colour))
    configs = root / "decoded"
    configs.mkdir()
    # A workbook: sheet -> rows. Sheet 2 holds settings, not products.
    (configs / "charge_cfg.json").write_text(json.dumps({"1": {"101": {"id": 101, "name": "元宝(6元)", "cny": 6, "type": 1},
                                                               "102": {"id": 102, "name": "元宝(30元)", "cny": 30, "type": 2}},
                                                         "2": {"1": {"key": "rate", "val": 10}}}, ensure_ascii=False), encoding="utf-8")
    # Gift packs bought through a recharge entry, and an arena shop priced in game currency.
    (configs / "gift_cfg.json").write_text(json.dumps({"giftInfo": {"7": {"gift_name": "成长礼包", "charge_id": 102}}},
                                                      ensure_ascii=False), encoding="utf-8")
    # Twelve stages in two chapters, and a reward page that says nothing about the amount of content.
    stages = {str(i): {"name": f"第{i}关"} for i in range(1, 13)}
    (configs / "stage_cfg.json").write_text(json.dumps(
        {"1": {key: {"chapter_name": f"第{1 + int(key) // 7}章", "fc": 1} for key in stages}, "2": stages,
         "3": {str(i): {"reward": i} for i in range(40)}}, ensure_ascii=False), encoding="utf-8")
    (configs / "arena_shop_cfg.json").write_text(json.dumps([{"id": 1, "price": 500}]), encoding="utf-8")
    return folder, cache, screens, configs
