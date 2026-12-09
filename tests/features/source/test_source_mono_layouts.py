import pytest
from grea.features.source.mono_layouts import layout_node
from UnityPy.helpers.TypeTreeNode import TypeTreeNode
from UnityPy.helpers.TypeTreeHelper import read_typetree,write_typetree
from UnityPy.streams import EndianBinaryWriter,EndianBinaryReader


def prefix():
    rows=[dict(m_Type='MonoBehaviour',m_Name='Base',m_Level=0,m_ByteSize=-1,m_Version=1,m_MetaFlag=0),dict(m_Type='string',m_Name='m_Name',m_Level=1,m_ByteSize=-1,m_Version=1,m_MetaFlag=32768),dict(m_Type='Array',m_Name='Array',m_Level=2,m_ByteSize=-1,m_Version=1,m_MetaFlag=0),dict(m_Type='int',m_Name='size',m_Level=3,m_ByteSize=4,m_Version=1,m_MetaFlag=0),dict(m_Type='char',m_Name='data',m_Level=3,m_ByteSize=1,m_Version=1,m_MetaFlag=0)]
    return TypeTreeNode.from_list(rows)


def test_explicit_layout_retains_string_array_and_signed_pointer():
    node=layout_node(prefix(),[dict(name='assemblies',kind='array',element=dict(kind='string')),dict(name='root',kind='pptr')])
    data=dict(m_Name='sample',assemblies=['Main.dll','依赖'],root=dict(m_FileID=2,m_PathID=-9007199254740993))
    writer=EndianBinaryWriter(endian='<');write_typetree(data,node,writer,None)
    assert read_typetree(node,EndianBinaryReader(writer.bytes,endian='<'),as_dict=True,byte_size=len(writer.bytes))==data


@pytest.mark.parametrize('fields',[[dict(name='m_Name',kind='string')],[dict(name='a',kind='array',element=dict(kind='unsupported'))],[dict(name='../x',kind='string')]])
def test_layout_rejects_ambiguous_or_unsupported_fields(fields):
    with pytest.raises(ValueError):layout_node(prefix(),fields)


def test_layout_bounds_depth_before_source_decode():
    field=dict(name='data',kind='string')
    for _ in range(20):field=dict(name='data',kind='array',element=field)
    with pytest.raises(ValueError,match='budget'):layout_node(prefix(),[field])
