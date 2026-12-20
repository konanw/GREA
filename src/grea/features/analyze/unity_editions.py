"""Layouts of objects that the editions of Unity for China write with more fields than Unity itself.

A Player and most bundles carry no type information, and the library then assumes Unity's own layout. Tuanjie and some
builds of Unity for China (versions that end in ``c1``) add numbers to textures and GameObjects, and not every version
adds the same ones. The known layouts are tried on objects of the file, and one is used only when it reads them to
their last byte with sound values; otherwise the objects stay unreadable and are reported, never read wrongly.
"""

import copy
import functools
import re

VERSION = re.compile(r"\d+\.\d+\.\d+(t\d+|[abfp]\d+c\d+)")
# class id -> layouts as {field: how many 4-byte fields follow it that Unity does not have}
EXTRA = {28: ({"m_StreamData": 6},                                                # Unity 2021.2 and 2021.3 for China
              {"m_MipsStripped": 5, "m_StreamData": 6},                           # Tuanjie 2022.3.61
              {"m_MipsStripped": 5, "m_TextureFormat": 1, "m_StreamData": 6}),    # Tuanjie 2022.3.62
         1: ({"m_Layer": 1},)}                                                    # Tuanjie
PROBES = 3


@functools.lru_cache(maxsize=32)
def _layout(class_id, version, index):
    from UnityPy.helpers import Tpk
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode

    node, extra = Tpk.get_typetree_node(class_id, version), EXTRA[class_id][index]
    children = []  # the library shares its nodes, so a changed root is a new one
    for child in node.m_Children:
        children.append(child)
        children += [TypeTreeNode(m_Level=1, m_Type="int", m_Name=f"added_{child.m_Name}_{number}", m_ByteSize=4, m_Version=1,
                                  m_MetaFlag=0) for number in range(extra.get(child.m_Name, 0))]
    return TypeTreeNode(m_Level=0, m_Type=node.m_Type, m_Name=node.m_Name, m_ByteSize=node.m_ByteSize, m_Version=node.m_Version,
                        m_Children=children, m_MetaFlag=node.m_MetaFlag)


def _reads(objects, node=None):
    try:
        for obj in objects:
            value = obj.read_typetree(node) if node is not None else obj.read_typetree()
            if value.get("m_TextureDimension", 2) != 2:  # a layout can end at the right byte and still be shifted
                return False
    except Exception:  # noqa: BLE001 - the library raises many kinds for a layout that does not fit
        return False
    return True


def apply(file):
    """Give the objects of one serialized file without type information the layout they were written with.

    The first objects of a kind decide for all of it. Where they do not agree, such as textures that WeChat's texture
    tool wrote again beside others that it left alone, every object gets the layout that fits it."""
    if file._enable_type_tree or not VERSION.match(str(file.unity_version)):
        return
    version = tuple(file.version)
    for kind in file.types:
        if kind.class_id not in EXTRA or getattr(kind, "node", None) is not None:
            continue
        layouts = [_layout(kind.class_id, version, index) for index in range(len(EXTRA[kind.class_id]))]
        objects = [obj for obj in file.objects.values() if obj.serialized_type is kind]
        fitting = {next((index for index, node in enumerate(layouts) if _reads([obj], node)), None)
                   for obj in objects[:PROBES] if not _reads([obj])}
        if kind.class_id == 1 and len(fitting) == 1:
            kind.node = layouts[fitting.pop()] if None not in fitting else None
        elif kind.class_id != 1:
            for obj in objects:
                node = None if _reads([obj]) else next((node for node in layouts if _reads([obj], node)), None)
                if node is not None:
                    obj.serialized_type = copy.copy(kind)
                    obj.serialized_type.node = node
