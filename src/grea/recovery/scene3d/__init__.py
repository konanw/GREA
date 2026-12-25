"""Engine-neutral 3D scene assembly: glTF-binary writing and the maths it needs.

This package knows nothing about any particular source engine. It takes a plain
description of a scene (nodes, meshes, skins, materials, pre-sampled animation
channels) and writes it as glTF-binary (``.glb``), and it carries the small
pure-Python vector / matrix / quaternion helpers (:mod:`linalg`) that building
such a description needs. Engine adapters (for example the LayaAir recovery
adapter) resolve their own formats into this description and call :func:`build_glb`;
any engine-specific coordinate handling, such as a handedness or axis flip, is the
caller's job to apply before handing data in, so this layer can be shared.
"""

from . import linalg
from .gltf import (
    ARRAY_BUFFER,
    ELEMENT_ARRAY_BUFFER,
    FLOAT,
    UNSIGNED_INT,
    UNSIGNED_SHORT,
    GlbBuilder,
)
from .scene import build_glb

__all__ = [
    "linalg",
    "GlbBuilder",
    "build_glb",
    "FLOAT",
    "UNSIGNED_SHORT",
    "UNSIGNED_INT",
    "ARRAY_BUFFER",
    "ELEMENT_ARRAY_BUFFER",
]
