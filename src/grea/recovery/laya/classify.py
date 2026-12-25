"""Identify LayaAir cache files by their content, not their (often hashless) names."""

import struct


class Kind:
    """The content classes the adapter sorts files into."""

    PNG = "png"
    JPG = "jpg"
    KTX = "ktx"
    CONFIG_ARCHIVE = "config-archive"  # a ZIP of config tables stored without its leading 'P'
    MP3 = "mp3"
    MODEL = "model"  # LAYAMODEL binary mesh
    ANIMATION = "animation"  # LAYAANIMATION binary clip
    SHADER = "shader"  # Shader3D blob
    GLSL = "glsl"  # GLSL include text
    INTERFACE = "interface"  # FairyGUI package
    JSON = "json"  # a JSON object
    JSON_LIST = "json-list"  # a JSON array
    LAYA_STRING = "laya-string"  # a uint16-prefixed LAYA* text payload (often JSON)
    OTHER = "other"


_KTX_MAGIC = b"\xabKTX 11"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_MP3_FRAME = (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")


def _laya_string(head):
    """Return the leading uint16-length-prefixed ASCII token, or ``""``."""
    if len(head) < 2:
        return ""
    length = struct.unpack_from("<H", head, 0)[0]
    if not 1 <= length <= 64:
        return ""
    return head[2 : 2 + min(length, 32)].decode("latin-1", "replace")


def classify(head):
    """Classify a file from its first bytes (at least 64 are recommended)."""
    if head[:8] == _PNG_MAGIC:
        return Kind.PNG
    if head[:3] == b"\xff\xd8\xff":
        return Kind.JPG
    if head[:7] == _KTX_MAGIC:
        return Kind.KTX
    # A LayaAir config-table package is a ZIP with its first byte ('P', 0x50) dropped,
    # so it begins at the rest of the local-file-header signature.
    if head[:4] == b"\x4b\x03\x04\x14":
        return Kind.CONFIG_ARCHIVE
    if head[:3] == b"ID3" or head[:2] in _MP3_FRAME:
        return Kind.MP3
    if head[:4] == b"FGUI":
        return Kind.INTERFACE
    if head[:8] == b"Shader3D":
        return Kind.SHADER
    if head[:7] in (b"#ifndef", b"#ifdef "):
        return Kind.GLSL
    token = _laya_string(head)
    if token.startswith("LAYAMODEL"):
        return Kind.MODEL
    if token.startswith("LAYAANIMATION"):
        return Kind.ANIMATION
    if token.startswith("LAYA"):
        return Kind.LAYA_STRING
    stripped = head.lstrip()
    if stripped[:1] == b"{":
        return Kind.JSON
    if stripped[:1] == b"[":
        return Kind.JSON_LIST
    return Kind.OTHER


def json_category(document):
    """Group a decoded LayaAir JSON document into a readable category directory."""
    if isinstance(document, list):
        return "config"
    version = ""
    if isinstance(document, dict):
        version = document.get("version") or ""
    if not isinstance(version, str):
        version = ""
    if version.startswith("LAYAMATERIAL"):
        return "materials"
    if version.startswith(("LAYASCENE", "LAYAHIERARCHY", "LAYAPREFAB", "HIERARCHY", "LAYASPRITE3D")):
        return "scenes"
    if version.startswith("LAYAANIMATOR"):
        return "animations"
    if isinstance(document, dict) and any(key in document for key in ("props", "child", "_$child", "nodes")):
        return "scenes"
    return "config"
