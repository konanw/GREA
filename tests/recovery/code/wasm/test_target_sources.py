import copy,hashlib
import pytest
from grea.recovery.code.wasm.target_api import source_types,unavailable
from grea.recovery.code.wasm.target_sources import declared,merge,missing

VECTOR='''// A trimmed fixed-point vector.
using System;
#if UNITY_EDITOR
using UnityEditor;
#endif
namespace Fixed.Math
{
    /* "struct Ghost {" inside a comment */
    [Serializable]
    public partial struct Vector : IEquatable<Vector>
    {
        public const string Brace = "{ not a block }";
        public static readonly Vector zero, one = new Vector(1, 1);
        public long x, y;
        private static readonly long[] Table = { 1, 2, 3 };
        public long this[int index] { get { return index == 0 ? x : y; } }
        public Vector(long x, long y) { this.x = x; this.y = y; }
        public long sqrMagnitude => x * x + y * y;
        public Vector normalized { get { return this; } }
        public static long Dot(Vector a, Vector b) { return a.x * b.x + a.y * b.y; }
        public static T Pick<T>(T a, T b) where T : struct { return a; }
        public bool Equals(Vector other) => x == other.x && y == other.y;
        public static Vector operator +(Vector a, Vector b) { return new Vector(a.x + b.x, a.y + b.y); }
        public static Vector operator -(Vector a) => new Vector(-a.x, -a.y);
        public static bool operator ==(Vector a, Vector b) { return a.Equals(b); }
        public static bool operator !=(Vector a, Vector b) { return !a.Equals(b); }
        public static implicit operator Vector(long value) { return new Vector(value, value); }
        public event Action Changed;
        public delegate void Visitor(Vector v);
        public enum Axis { X, Y }
        public sealed class Pool<T, U> { public void Release() { } private Pool() { } }
    }
}
'''
EXTRA='''namespace Fixed.Math;
public partial struct Vector { public static Vector FromFloat(float x) { return default; } }
internal static class Helper { static Helper() { } public static int Count; }
'''


def method(name,flags=0x6,parameters=0,owner=0):return dict(name=name,flags=flags,parameterCount=parameters,declaringType=owner)


def test_members_are_read_from_declarations_only():
    types=declared(VECTOR);vector=types['Fixed.Math.Vector']
    assert set(types)=={'Fixed.Math.Vector','Fixed.Math.Vector.Pool`2'}
    assert vector['methods']=={'Dot','Pick','Equals'}and vector['properties']=={'Item','sqrMagnitude','normalized'}
    assert vector['fields']=={'Brace','zero','one','x','y','Table'}and vector['events']=={'Changed'}
    assert vector['operators']=={'+','-','==','!=','implicit'}and vector['constructors']and vector['value']
    assert types['Fixed.Math.Vector.Pool`2']['methods']=={'Release'}and not types['Fixed.Math.Vector.Pool`2']['value']


def test_partial_declarations_add_up_and_file_scoped_namespaces_are_followed():
    types=merge([declared(VECTOR),declared(EXTRA)])
    assert types['Fixed.Math.Vector']['methods']=={'Dot','Pick','Equals','FromFloat'}
    assert types['Fixed.Math.Helper']['fields']=={'Count'}and types['Fixed.Math.Helper']['constructors']


@pytest.mark.parametrize('row,reason',[
    (method('Dot'),None),(method('Cross'),'method Cross'),
    (method('get_sqrMagnitude',0x806),None),(method('get_magnitude',0x806),'property magnitude'),
    (method('get_Item',0x806,1),None),(method('get_x',0x806),None),
    (method('get_Dot'),'method get_Dot'),
    (method('op_Addition',0x816,2),None),(method('op_UnaryNegation',0x816,1),None),(method('op_Multiply',0x816,2),'operator *'),
    (method('op_Implicit',0x816,1),None),(method('op_Explicit',0x816,1),'operator explicit'),
    (method('.ctor',0x1806,2),None),(method('.ctor',0x1806),None),(method('.cctor',0x1816),None),
    (method('add_Changed',0x806,1),None),(method('remove_Gone',0x806,1),'event Gone'),
    (method('System.IComparable.CompareTo',0x1e1,1),None)])
def test_original_methods_are_matched_by_the_member_they_compile_to(row,reason):
    assert missing(declared(VECTOR)['Fixed.Math.Vector'],row)==reason


def test_a_class_without_a_declared_constructor_has_none():
    surface=declared('class Box { public int Size; }')['Box']
    assert missing(surface,method('.ctor',0x1806))=='a constructor'


@pytest.mark.parametrize('text',['class A { void M() { }','class A { } }','class A { string s = "open; }','/* open'])
def test_a_source_that_cannot_be_followed_is_refused(text):
    with pytest.raises(ValueError):declared(text)


def fixture(tmp_path):
    (tmp_path/'Vector.cs').write_text(VECTOR);(tmp_path/'Extra.cs').write_text(EXTRA)
    pin=lambda name:dict(path=name,sha256=hashlib.sha256((tmp_path/name).read_bytes()).hexdigest())
    types=[dict(index=0,name='Vector',namespace='Fixed.Math',byvalTypeIndex=10,declaringIl2CppTypeIndex=-1),
           dict(index=1,name='User',namespace='Game',byvalTypeIndex=11,declaringIl2CppTypeIndex=-1),
           dict(index=2,name='Pool`2',namespace='',byvalTypeIndex=12,declaringIl2CppTypeIndex=10)]
    methods=[method('Dot'),method('DistanceSquare'),method('Anything',owner=1),method('Release',owner=2),method('Lease',owner=2)]
    return dict(types=types,methods=methods),dict(targetApiBindings=dict(sources=[pin('Vector.cs'),pin('Extra.cs')]))


def test_only_members_of_supplied_types_are_checked(tmp_path):
    md,spec=fixture(tmp_path);check=unavailable(spec,tmp_path,md)
    assert set(source_types(spec['targetApiBindings']['sources'],tmp_path,md['types']))=={0,2}
    assert check(0)is None and check(2)is None and check(3)is None
    assert check(1)=='Target source for Fixed.Math.Vector does not declare method DistanceSquare'
    assert check(4)=='Target source for Fixed.Math.Vector.Pool`2 does not declare method Lease'
    assert unavailable({},tmp_path,md)is None and unavailable(dict(targetApiBindings=dict(methods=[],fields=[])),tmp_path,md)is None
    # Fields of a supplied type: a declared field or property is there, another name is not; other types are not judged.
    assert not check.field(0,'zero') and not check.field(0,'one') and not check.field(0,'normalized')
    assert check.field(0,'left90') and not check.field(1,'left90')


def test_a_reviewed_binding_replaces_the_missing_member(tmp_path):
    md,spec=fixture(tmp_path);spec['targetApiBindings']['methods']=[dict(metadataMethodIndex=1)]
    assert unavailable(spec,tmp_path,md)(1)is None


@pytest.mark.parametrize('change',['pin','emitted','foreign','ambiguous','repeated','empty','shape'])
def test_target_sources_must_be_pinned_dependency_definitions(tmp_path,change):
    md,spec=fixture(tmp_path);spec=copy.deepcopy(spec);rows=spec['targetApiBindings']['sources']
    if change=='pin':(tmp_path/'Vector.cs').write_text(VECTOR+'// changed')
    if change=='emitted':spec['typeIndices']=[0]
    if change=='foreign':md['types'][0]['name']='Other';del rows[1]
    if change=='ambiguous':md['types'].append(dict(index=3,name='Vector',namespace='Fixed.Math',byvalTypeIndex=13,declaringIl2CppTypeIndex=-1))
    if change=='repeated':rows.append(rows[0])
    if change=='empty':rows.clear()
    if change=='shape':rows[0]['assembly']='Fixed'
    with pytest.raises(ValueError):unavailable(spec,tmp_path,md)
