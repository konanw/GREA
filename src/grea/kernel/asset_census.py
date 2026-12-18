"""Classify asset files by kind and add up their count and bytes.

Shared by the package analysis (``research scan-package``) and the art inventory of a Unity project, so both use the
same kinds and the same rules. A kind comes from the file name and, where names say nothing, from the first bytes.
Unity project extensions are included, so a project's ``Assets/`` can be counted with the same table.
"""

from pathlib import PurePosixPath

KINDS = ("image", "audio", "video", "font", "prefab", "scene", "spine", "dragonbones", "live2d", "model", "material",
         "shader", "animation", "effect", "config", "text", "code", "native-code", "bundle", "archive", "other")

LABELS = {"image": "图片与纹理", "audio": "声音", "video": "视频", "font": "字体", "prefab": "Prefab", "scene": "场景",
          "spine": "Spine", "dragonbones": "DragonBones", "live2d": "Live2D", "model": "模型", "material": "材质",
          "shader": "Shader", "animation": "动画", "effect": "特效", "config": "配置文件", "text": "文本",
          "code": "脚本代码", "native-code": "原生库", "bundle": "资源包", "archive": "压缩包", "other": "其他"}

EXTENSIONS = {
    "image": (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tga", ".psd", ".astc", ".pkm", ".pvr", ".ktx",
              ".ktx2", ".dds", ".exr", ".hdr", ".tif", ".tiff", ".svg"),
    "audio": (".mp3", ".ogg", ".wav", ".m4a", ".aac", ".flac", ".aiff", ".aif", ".opus", ".bank", ".bnk", ".wem",
              ".acb", ".awb", ".resource"),
    "video": (".mp4", ".webm", ".mov", ".m4v", ".avi", ".usm", ".ogv"),
    "font": (".ttf", ".otf", ".woff", ".woff2", ".fnt", ".fontsettings"),
    "prefab": (".prefab",),
    "scene": (".unity", ".fire", ".scene"),
    "live2d": (".moc3", ".moc"),
    "model": (".fbx", ".obj", ".gltf", ".glb", ".blend", ".dae", ".mesh", ".3ds"),
    "material": (".mat", ".mtl", ".mtl.json"),
    "shader": (".shader", ".shadergraph", ".cginc", ".hlsl", ".glsl", ".effect", ".compute", ".shadervariants"),
    "animation": (".anim", ".controller", ".overridecontroller", ".playable", ".mask"),
    "effect": (".particle", ".plist.particle", ".vfx"),
    "config": (".json", ".xml", ".csv", ".tsv", ".yaml", ".yml", ".ini", ".cfg", ".plist", ".pb", ".proto",
               ".conf", ".asset", ".bytes", ".xlsx", ".db", ".sqlite"),
    "text": (".txt", ".md", ".lang", ".po", ".strings"),
    "code": (".js", ".mjs", ".jsc", ".ts", ".lua", ".luac", ".cs", ".dll", ".dex", ".wasm", ".py"),
    "native-code": (".so", ".dylib", ".a"),
    "bundle": (".unity3d", ".ab", ".assetbundle", ".bundle", ".assets", ".ress", ".unityweb", ".data"),
    "archive": (".zip", ".7z", ".rar", ".gz", ".br", ".apk", ".obb", ".wxapkg", ".xapk", ".tar"),
}
_BY_EXTENSION = {ext: kind for kind, exts in EXTENSIONS.items() for ext in exts}
# Names that say more than their extension.
_SUFFIXES = (("_ske.json", "dragonbones"), ("_tex.json", "dragonbones"), (".dbbin", "dragonbones"),
             (".model3.json", "live2d"), (".motion3.json", "live2d"), (".physics3.json", "live2d"),
             (".skel", "spine"), (".skel.bytes", "spine"), (".atlas", "spine"), (".atlas.txt", "spine"),
             (".spine", "spine"), (".dll.bytes", "code"), (".lua.txt", "code"), (".lua.bytes", "code"),
             (".unityweb", "bundle"), (".resS", "bundle"))
_MAGIC = ((b"\x89PNG", "image"), (b"\xff\xd8\xff", "image"), (b"RIFF", "audio"), (b"OggS", "audio"), (b"ID3", "audio"),
          (b"UnityFS", "bundle"), (b"UnityWeb", "bundle"), (b"UnityRaw", "bundle"), (b"\x1bLua", "code"),
          (b"\x1bLJ", "code"), (b"\x7fELF", "native-code"), (b"PK\x03\x04", "archive"), (b"dex\n", "code"),
          (b"\x00asm", "code"), (b"\xabKTX", "image"), (b"\x13\xab\xa1\x5c", "image"), (b"OTTO", "font"),
          (b"\x00\x01\x00\x00", "font"), (b"wOFF", "font"))


def kind_of(name, head=b""):
    """The kind of one file. ``head`` (first bytes) settles names without a known extension."""
    lower = name.lower()
    for suffix, kind in _SUFFIXES:
        if lower.endswith(suffix.lower()):
            return kind
    suffix = PurePosixPath(lower).suffix
    if suffix in _BY_EXTENSION:
        return _BY_EXTENSION[suffix]
    if suffix and suffix[1:].isdigit() and PurePosixPath(lower).stem.endswith(".mp3"):
        return "audio"
    for magic, kind in _MAGIC:
        if head.startswith(magic):
            return kind
    if head[4:8] == b"ftyp":
        return "video"
    return "other"


class Census:
    """Count and bytes per kind, with a few example locations for each."""

    def __init__(self, examples=5):
        self.rows, self.examples = {}, examples

    def add(self, kind, size, location=None):
        row = self.rows.setdefault(kind, dict(kind=kind, files=0, bytes=0, examples=[]))
        row["files"] += 1
        row["bytes"] += int(size)
        if location is not None and len(row["examples"]) < self.examples:
            row["examples"].append(location)

    def add_file(self, name, size, head=b"", location=None):
        kind = kind_of(name, head)
        self.add(kind, size, name if location is None else location)
        return kind

    def get(self, kind):
        return self.rows.get(kind, dict(kind=kind, files=0, bytes=0, examples=[]))

    def total(self):
        return sum(row["bytes"] for row in self.rows.values())

    def as_rows(self):
        """Rows in the order of ``KINDS``, largest unknown kinds last."""
        order = {kind: index for index, kind in enumerate(KINDS)}
        return [dict(row) for row in sorted(self.rows.values(), key=lambda row: (order.get(row["kind"], len(KINDS)), row["kind"]))]
