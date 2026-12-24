"""LayaAir resource adapter: read a LayaAir resource cache and export an AI-readable tree.

This package reads a directory of LayaAir engine resources (a running cache or an
unpacked resource folder, whose files are often hash-named without extensions) and
classifies them by content. Binary ``LAYAMODEL`` meshes are decoded to glTF-binary
(``.glb``); pictures, scenes, materials, shaders, animations, interface packages,
audio and configuration tables are sorted into a readable layout with an index.

The engine format notes are taken from the public MIT LayaAir sources
(``layabox/LayaAir``); see ``model.py`` for the exact mesh layout. Nothing in the
input is executed: every file is read as bytes and identified by its magic number.
"""

from .classify import Kind, classify, json_category
from .model import LayaModelError, LayaUnsupported, parse_model, write_glb

__all__ = [
    "Kind",
    "classify",
    "json_category",
    "LayaModelError",
    "LayaUnsupported",
    "parse_model",
    "write_glb",
]
