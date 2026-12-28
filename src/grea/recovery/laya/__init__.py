"""LayaAir resource adapter: read a LayaAir resource cache and export an AI-readable tree.

This package reads a directory of LayaAir engine resources (a running cache or an
unpacked resource folder, whose files are often hash-named without extensions) and
classifies them by content. Binary ``LAYAMODEL`` meshes are decoded to glTF-binary
(``.glb``); pictures, scenes, materials, shaders, animations, interface packages,
audio and configuration tables are sorted into a readable layout with an index.

The engine format notes are taken from the public MIT LayaAir sources
(``layabox/LayaAir``); see ``model.py`` for the exact mesh layout. Nothing in the
input is executed: every file is read as bytes and identified by its magic number.

``game.py``, ``project.py`` and the modules they use turn a whole LayaAir 2.x game into native
Unity assets instead: ``.lh``, ``.ls``, ``.lm``, ``.lani`` and ``.lmat`` with their materials and particles.
"""

from .animation import LayaAnimationError, parse_clip
from .baked import BakedTextureError, frame_base_pixel, frame_matrices, read_float_ktx
from .character import baked_animation, resolve as resolve_character
from .classify import Kind, classify, json_category
from .model import LayaModelError, LayaUnsupported, parse_model, write_glb
from .skin import global_joints

__all__ = [
    "Kind",
    "classify",
    "json_category",
    "LayaModelError",
    "LayaUnsupported",
    "parse_model",
    "write_glb",
    "global_joints",
    "parse_clip",
    "LayaAnimationError",
    "read_float_ktx",
    "frame_matrices",
    "frame_base_pixel",
    "BakedTextureError",
    "baked_animation",
    "resolve_character",
]
