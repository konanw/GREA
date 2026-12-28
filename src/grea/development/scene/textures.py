"""How much graphics memory a texture takes on a platform, worked out from its size and import settings.

PNG and JPG say nothing about this: the graphics chip cannot read them, so they are unpacked. Only the import format
counts. The rules were compared with what Unity itself makes of the same pictures on four platforms."""
from dataclasses import dataclass
from pathlib import Path
import re

from grea.kernel.unity_texture_data import needed

TARGETS = {"Android": ("Android",), "iOS": ("iOS", "iPhone"), "WebGL": ("WebGL",), "Standalone": ("Standalone",), "MiniGame": ("WeixinMiniGame", "MiniGame", "WebGL")}
FAMILY = {"iOS": "astc", "WebGL": "dxt", "Standalone": "desktop", "MiniGame": "astc"}   # Android depends on the project
RGBA32, HALF, ALPHA = 4, 17, 1
NORMAL_MAP, SPRITES, SINGLE_CHANNEL = 1, (2, 8), 10   # textureType
CUBE, ARRAY = 2, 4                                                    # textureShape
# What "automatic" becomes: (without alpha, with alpha) for low, normal and high quality.
AUTOMATIC = {"astc": {3: (51, 51), 1: (50, 50), 2: (48, 48)}, "etc2": {3: (34, 47), 1: (34, 47), 2: (34, 47)}, "dxt": {3: (10, 12), 1: (10, 12), 2: (10, 12)},
             "desktop": {3: (10, 12), 1: (10, 12), 2: (25, 25)}}
ANDROID = re.compile(r"m_BuildTarget: Android\s+m_Formats: (\d\d)")
ASTC = "03"   # in the list of formats of the project settings
NAMES = {1: "Alpha8", 3: "RGB24", 4: "RGBA32", 7: "RGB565", 10: "DXT1", 12: "DXT5", 13: "RGBA4444", 17: "RGBAHalf", 20: "RGBAFloat", 24: "BC6H", 25: "BC7", 26: "BC4",
         27: "BC5", 28: "DXT1 Crunched", 29: "DXT5 Crunched", 30: "PVRTC 2", 31: "PVRTC 2", 32: "PVRTC 4", 33: "PVRTC 4", 34: "ETC", 41: "EAC", 45: "ETC2", 47: "ETC2 RGBA",
         62: "RG16", 63: "R8", 64: "ETC Crunched", 65: "ETC2 Crunched"}
NAMES.update({first + index: f"ASTC {side}x{side}" for first in (48, 54, 66) for index, side in enumerate((4, 5, 6, 8, 10, 12))})
UNPACKED = {28: 10, 29: 12, 64: 34, 65: 47}   # a crunched texture is unpacked to the plain format before it reaches the graphics chip
PLAIN = {1, 2, 3, 4, 5, 7, 9, 13, 14, 15, 16, 17, 18, 19, 20, 22, 62, 63}
BY_FOUR = {10, 12, 24, 25, 26, 27, 34, 45, 46, 47}   # cannot take a side that is no multiple of four
FIELD = {name: re.compile(rf"^\s+{name}: (-?\d+)$", re.M) for name in
         ("enableMipMap", "nPOTScale", "alphaUsage", "textureType", "textureShape", "isReadable", "maxTextureSize", "textureFormat", "textureCompression", "overridden", "flipbookRows", "flipbookColumns")}
PLATFORM = re.compile(r"^  - serializedVersion: \d+\n    buildTarget: ([^\n]+)\n((?:    .*\n)*)", re.M)
OPAQUE = {".jpg", ".jpeg", ".bmp"}
LARGEST_FILE = 512 * 1024 ** 2


class Unmeasured(ValueError):
    """Why the memory of a texture is not known."""


@dataclass
class Texture:
    """One texture as it arrives on the platform."""
    path: str
    width: int
    height: int
    source: tuple
    format: str
    packed: bool
    mipmaps: bool
    bytes: int
    picture: bool        # a sprite or interface picture, which is never drawn far away
    note: str = ""       # why it could not be packed: "sides" are no multiple of four, or "mipmaps" need a power of two


def _number(name, text, instead=0):
    match = FIELD[name].search(text)
    return int(match[1]) if match else instead


def _size(path):
    """(width, height, has alpha) of a picture file."""
    if path.suffix.lower() == ".exr":
        raise Unmeasured("EXR files are not read")
    if path.suffix.lower() == ".hdr":
        match = re.search(rb"[-+]Y (\d+) [-+]X (\d+)", path.open("rb").read(4096))
        if not match:
            raise Unmeasured("the HDR file states no size")
        return int(match[2]), int(match[1]), False
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None
    try:
        with Image.open(path) as image:
            return image.width, image.height, path.suffix.lower() not in OPAQUE and ("A" in image.getbands() or "transparency" in image.info)
    except (OSError, ValueError, SyntaxError) as error:
        raise Unmeasured("the picture cannot be read") from error


def _settings(meta, platform):
    """(largest side, format number or -1, quality) for the platform."""
    default, own = None, {}
    for target, body in PLATFORM.findall(meta):
        row = (_number("maxTextureSize", body, 2048), _number("textureFormat", body, -1), _number("textureCompression", body, 1))
        if target == "DefaultTexturePlatform":
            default = row
        elif _number("overridden", body):
            own[target] = row
    return next((own[target] for target in TARGETS[platform] if target in own), default) or (_number("maxTextureSize", meta, 2048), -1, 1)


def _power(side):
    """The closest power of two."""
    low = 1 << max(0, side.bit_length() - 1)
    return low if side - low < 2 * low - side else 2 * low


def packing(root, platform):
    """What a platform packs textures into when their settings leave it open."""
    if platform != "Android":
        return FAMILY[platform]
    try:
        text = (Path(root) / "ProjectSettings/ProjectSettings.asset").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    chosen = ANDROID.search(text)
    return "astc" if chosen and chosen[1] == ASTC else "etc2"


def _chain(width, height, number, mipmaps):
    """Bytes of a texture with all its smaller copies."""
    levels = max(width, height).bit_length() if mipmaps else 1
    return sum(needed(max(1, width >> level), max(1, height >> level), number) for level in range(levels))


def imported(root, path, platform, family=None):
    """The texture a picture file becomes on ``platform``."""
    file = Path(root) / path
    try:
        meta = Path(f"{file}.meta").read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise Unmeasured("it has no import settings") from error
    if "TextureImporter:" not in meta:
        raise Unmeasured("it is not imported as a texture")
    width, height, alpha = _size(file)
    source = (width, height)
    largest, number, quality = _settings(meta, platform)
    kind, shape = _number("textureType", meta), _number("textureShape", meta, 1)
    if _number("nPOTScale", meta, 1) and kind not in SPRITES:
        width, height = _power(width), _power(height)
    if max(width, height) > largest:
        share = largest / max(width, height)
        width, height = max(1, round(width * share)), max(1, round(height * share))
    alpha = {0: False, 2: True}.get(_number("alphaUsage", meta, 1), alpha)
    note, family, mipmaps = "", family or packing(root, platform), bool(_number("enableMipMap", meta))
    if number < 0:
        if kind == NORMAL_MAP and family != "etc2":
            alpha = True   # two of its channels are kept apart, which takes the format with alpha
        number = RGBA32 if not quality else AUTOMATIC[family].get(quality, AUTOMATIC[family][1])[alpha]
        if kind == SINGLE_CHANNEL and family != "astc":
            number = ALPHA
        if file.suffix.lower() in (".hdr", ".exr") and quality:
            number = 24 if family == "dxt" else 66 + 2 if family == "astc" else HALF
    number = UNPACKED.get(number, number)
    layers = 1
    if shape == ARRAY:
        rows, columns = max(1, _number("flipbookRows", meta, 1)), max(1, _number("flipbookColumns", meta, 1))
        width, height, layers = width // columns, height // rows, rows * columns
    elif shape == CUBE and width == 2 * height:
        width, height, layers = height // 2, height // 2, 6
    if number not in PLAIN and mipmaps and (width & width - 1 or height & height - 1):
        note, number = "mipmaps", RGBA32   # Unity gives up on every packed format, even one that was chosen by hand
    elif number in BY_FOUR and (width % 4 or height % 4):
        note, number = "sides", RGBA32
    size = _chain(width, height, RGBA32 if number == 3 else number, mipmaps) * layers   # a graphics chip has no format of three bytes
    if not size:
        raise Unmeasured("the size of its format is not known")
    return Texture(path, width, height, source, NAMES.get(number, str(number)), number not in PLAIN, mipmaps, size, kind in SPRITES, note)


ASSET = {name: re.compile(rf"^  {name}: (\d+)$", re.M) for name in ("m_Width", "m_Height", "m_TextureFormat", "m_Format", "m_MipCount", "m_CompleteImageSize", "m_Depth", "m_ImageCount")}


def stored(path, body):
    """A texture that is kept as a Unity asset: its format is fixed, whatever the platform."""
    value = {name: int(match[1]) for name, pattern in ASSET.items() if (match := pattern.search(body))}
    width, height, number = value.get("m_Width", 0), value.get("m_Height", 0), value.get("m_TextureFormat", value.get("m_Format", 0))
    layers = value.get("m_Depth", 1) or 1
    mipmaps = value.get("m_MipCount", 1) > 1
    size = _chain(width, height, UNPACKED.get(number, number), mipmaps) * layers
    if not size:
        raise Unmeasured("the size of its format is not known")
    return Texture(path, width, height, (width, height), NAMES.get(number, str(number)), number not in PLAIN, mipmaps, size, False)
