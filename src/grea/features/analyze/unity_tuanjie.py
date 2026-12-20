"""Layouts of objects that Tuanjie, Unity's edition for China, writes with more fields than the Unity version it is based on.

A Player and most bundles carry no type information, and the library then assumes Unity's own layout. Compared with
2022.3, Tuanjie 2022.3.62 has twelve more numbers in a texture (after ``m_MipsStripped``, ``m_TextureFormat`` and its end)
and one after ``m_Layer`` of a GameObject. The library checks that an object is read to its last byte, so a version
with yet another layout is reported as unreadable instead of being read wrongly.
"""

import functools
import re

VERSION = re.compile(r"\d+\.\d+\.\d+t\d+")
# class id -> {field: how many 4-byte fields follow it that Unity does not have}
EXTRA = {28: {"m_MipsStripped": 5, "m_TextureFormat": 1, "m_StreamData": 6}, 1: {"m_Layer": 1}}


@functools.lru_cache(maxsize=32)
def _layout(class_id, version):
    from UnityPy.helpers import Tpk
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode

    node = Tpk.get_typetree_node(class_id, version)  # shared by the library, so a changed root is a new one
    children = []
    for child in node.m_Children:
        children.append(child)
        children += [TypeTreeNode(m_Level=1, m_Type="int", m_Name=f"tuanjie_{child.m_Name}_{index}", m_ByteSize=4, m_Version=1,
                                  m_MetaFlag=0) for index in range(EXTRA[class_id].get(child.m_Name, 0))]
    return TypeTreeNode(m_Level=0, m_Type=node.m_Type, m_Name=node.m_Name, m_ByteSize=node.m_ByteSize, m_Version=node.m_Version,
                        m_Children=children, m_MetaFlag=node.m_MetaFlag)


def apply(file):
    """Give the objects of one serialized file without type information the layout they were written with."""
    if file._enable_type_tree or not VERSION.match(str(file.unity_version)):
        return
    for kind in file.types:
        if kind.class_id in EXTRA and getattr(kind, "node", None) is None:
            kind.node = _layout(kind.class_id, tuple(file.version))
