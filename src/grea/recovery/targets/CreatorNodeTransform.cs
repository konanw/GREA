using System;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        const int PositionBit = 1, RotationBit = 2, ScaleBit = 4;
        sealed partial class NativeReference {
            internal Vector3? Euler;
            internal Quaternion EulerRotation;
        }

        static Transform Tr(object r) => NativeNode(r).transform;
        static object EngineClass(string key) => (object)V.Index((object)V.GlobalValue("cc"), key);
        static float Num(object value) => (float)V.ToNumber(value);
        static object Key(object obj, string key) => (object)V.Index(obj,key);
        static float Field(object obj, string name, float fallback = 0) {
            object value = Key(obj,name);
            return V.IsUndefined(value) ? fallback : Num(value);
        }
        static Vector3 XYZ(object value) => new Vector3(Field(value,"x"), Field(value,"y"), Field(value,"z"));
        static Quaternion XYZW(object value) => new Quaternion(Field(value,"x"),Field(value,"y"),Field(value,"z"),Field(value,"w",1));
        static object ValueOut(object output, string type) =>
            V.IsNullish(output) ? (object)V.Construct(EngineClass(type),Array.Empty<object>()) : output;

        static object VectorValue(Vector3 value, object output = null, bool two = false) {
            object result = ValueOut(output,two ? "Vec2" : "Vec3");
            V.WriteProperty(result,"x",(double)value.x); V.WriteProperty(result,"y",(double)value.y);
            if (!two) V.WriteProperty(result,"z",(double)value.z);
            return result;
        }
        static object RotationValue(Quaternion value, object output = null) {
            object result = ValueOut(output,"Quat");
            VectorValue(new Vector3(value.x,value.y,value.z),result);
            V.WriteProperty(result,"w",(double)value.w);
            return result;
        }
        static object MatrixValue(Matrix4x4 matrix, object output = null) {
            object result = ValueOut(output,"Mat4");
            var buffer=Key(result,"m") as System.Collections.IList;
            for (int i=0; i<16; i++) {
                if (buffer!=null) buffer[i]=(double)matrix[i]; else V.WriteProperty(result,MatrixKey(i),(double)matrix[i]);
            }
            return result;
        }
        static string MatrixKey(int i) => "m"+i.ToString("00",System.Globalization.CultureInfo.InvariantCulture);
        static Matrix4x4 LocalMatrix(object r) {
            var t = Tr(r);
            return VersionLocalMatrix(r, Matrix4x4.TRS(t.localPosition,t.localRotation,t.localScale));
        }
        static Matrix4x4 WorldMatrix(object r) {
            var matrix = LocalMatrix(r);
            WorldRead(r);
            for (object p=Parent(r); p!=null; p=Parent(p)) {matrix=LocalMatrix(p)*matrix;WorldRead(p); }
            return matrix;
        }

        // Creator composes its Euler angles in Y-Z-X order.
        static Quaternion EulerRotation(Vector3 v) => Quaternion.AngleAxis(v.y,Vector3.up)
            * Quaternion.AngleAxis(v.z,Vector3.forward) * Quaternion.AngleAxis(v.x,Vector3.right);
        static Vector3 EulerValue(object r) {
            var state=Reference(r);
            var q=Tr(r).localRotation;
            if (state.Euler.HasValue && state.EulerRotation.Equals(q)) return state.Euler.Value;
            float test=q.x*q.y+q.z*q.w;
            if (Mathf.Abs(test)>.499999f)
                return new Vector3(0,Mathf.Sign(test)*2*Mathf.Atan2(q.x,q.w)*Mathf.Rad2Deg,Mathf.Sign(test)*90);
            float x=Mathf.Atan2(2*(q.x*q.w-q.y*q.z),1-2*(q.x*q.x+q.z*q.z));
            float y=Mathf.Atan2(2*(q.y*q.w-q.x*q.z),1-2*(q.y*q.y+q.z*q.z));
            return new Vector3(x,y,Mathf.Asin(Mathf.Clamp(2*test,-1,1)))*Mathf.Rad2Deg;
        }
        static void WriteEuler(object r,Vector3 angles) {
            var t=Tr(r);
            t.localRotation=EulerRotation(angles);
            Reference(r).Euler=angles;
            Reference(r).EulerRotation=t.localRotation;
        }

        static Vector3 VectorArgs(object[] a, Vector3 previous, bool uniform = false) {
            object first=Arg(a,0), y=Arg(a,1), z=Arg(a,2);
            if (V.IsObject(first)) return new Vector3(Field(first,"x"),Field(first,"y"),Field(first,"z",previous.z));
            if (uniform && V.IsUndefined(y)) return Vector3.one*Num(first);
            return new Vector3(Num(first),Num(y),V.IsUndefined(z) ? previous.z : Num(z));
        }
        static Quaternion RotationArgs(object[] a) => V.IsObject(Arg(a,0)) ? XYZW(a[0])
            : new Quaternion(Num(Arg(a,0)),Num(Arg(a,1)),Num(Arg(a,2)),Num(Arg(a,3)));
        static void SetPosition(object r, Vector3 value, bool world = false) {
            var t=Tr(r);
            if (world && Parent(r) is object parent) value=ParentPositionMatrix(parent).inverse.MultiplyPoint3x4(value);
            var old=t.localPosition;
            t.localPosition=value;
            if (NotifyIdentical || !old.Equals(value)) TransformChanged(r,PositionBit);
        }

        public static void NotifyLayoutPositionChanged(RectTransform node)
        {
            if (node && nodes.TryGetValue(node.gameObject, out var receiver))
                TransformChanged(receiver, PositionBit);
        }

        static void SetScale(object r, Vector3 value) {
            var t=Tr(r); var old=t.localScale;
            t.localScale=value;
            if (NotifyIdentical || !old.Equals(value)) TransformChanged(r,ScaleBit);
        }
        static void SetRotation(object r, Quaternion value, bool world = false) {
            var t=Tr(r);
            var old=t.localRotation;
            if (world) t.rotation=value; else t.localRotation=value;
            Reference(r).Euler=null;
            if (NotifyIdentical || !old.Equals(t.localRotation)) TransformChanged(r,RotationBit);
        }
        static void SetEuler(object r, Vector3 angles) {
            WriteEuler(r,angles);
            TransformChanged(r,RotationBit);
        }

        public static Vector3 ReadAnimatedEuler(GameObject target) => EulerValue(BindNode(target));
        public static void ApplyAnimatedEuler(GameObject target, Vector3 angles) => SetEuler(BindNode(target),angles);
        public static object ConvertUITransformPoint(GameObject target,object point,object output,bool toWorld)
        {
            var matrix=WorldMatrix(BindNode(target));
            return VectorValue((toWorld?matrix:matrix.inverse).MultiplyPoint3x4(XYZ(point)),output);
        }
        static void Setter(string name,int arity,Action<object,object[]> write) =>
            Method(name,arity,(r,a)=>{ write(r,a); return V.Undefined; });
        static void AxisProperty(string name,int axis,Func<object,Vector3> read,Action<object,Vector3> write) {
            Property(nodePrototype,name,r=>(double)read(r)[axis],(r,v)=>{
                var value=read(r); value[axis]=Num(v); write(r,value);
            });
        }


        static Rect ReadRect(object r) => new Rect(Field(r,"x"),Field(r,"y"),Field(r,"width"),Field(r,"height"));
        static object WriteRect(object output,Rect rect) {
            object r=ValueOut(output,"Rect");
            V.WriteProperty(r,"x",(double)rect.x); V.WriteProperty(r,"y",(double)rect.y);
            V.WriteProperty(r,"width",(double)rect.width); V.WriteProperty(r,"height",(double)rect.height);
            return r;
        }
        static void InstallRectQueries() {
            var prototype=(Record)Key(EngineClass("Rect"),"prototype");
            foreach(bool horizontal in new[]{true,false}) {
                string axis=horizontal?"x":"y", size=horizontal?"width":"height";
                Property(prototype,axis+"Min",r=>(double)Field(r,axis),(r,v)=>{
                    float maximum=Field(r,axis)+Field(r,size);
                    V.WriteProperty(r,axis,v); V.WriteProperty(r,size,(double)(maximum-Num(v)));
                });
                Property(prototype,axis+"Max",r=>(double)(Field(r,axis)+Field(r,size)),
                    (r,v)=>V.WriteProperty(r,size,(double)(Num(v)-Field(r,axis))));
            }
            prototype.DefineHidden("clone",V.HostFunction(0,(r,a)=>WriteRect(null,ReadRect(r))));
            prototype.DefineHidden("equals",V.HostFunction(1,(r,a)=>ReadRect(r).Equals(ReadRect(Arg(a,0)))));
            prototype.DefineHidden("contains",V.HostFunction(1,(r,a)=>{
                Rect box=ReadRect(r);var p=XYZ(Arg(a,0));
                return p.x>=box.xMin && p.y>=box.yMin && p.x<=box.xMax && p.y<=box.yMax;
            }));
            prototype.DefineHidden("containsRect",V.HostFunction(1,(r,a)=>{
                Rect box=ReadRect(r), other=ReadRect(Arg(a,0));
                return other.xMin>=box.xMin && other.yMin>=box.yMin && other.xMax<=box.xMax && other.yMax<=box.yMax;
            }));
            prototype.DefineHidden("intersects",V.HostFunction(1,(r,a)=>{
                Rect box=ReadRect(r), other=ReadRect(Arg(a,0));
                return box.xMax>=other.xMin && other.xMax>=box.xMin && box.yMax>=other.yMin && other.yMax>=box.yMin;
            }));
            foreach(bool union in new[]{false,true})
                prototype.DefineHidden(union?"union":"intersection",V.HostFunction(2,(r,a)=>{
                    Rect box=ReadRect(r), other=ReadRect(Arg(a,1));
                    var min=union?Vector2.Min(box.min,other.min):Vector2.Max(box.min,other.min);
                    var max=union?Vector2.Max(box.max,other.max):Vector2.Min(box.max,other.max);
                    return WriteRect(Arg(a,0),Rect.MinMaxRect(min.x,min.y,max.x,max.y));
                }));
        }

        static void InstallTransforms() {
            InstallRectQueries();
            for (int axis=0;axis<3;axis++) AxisProperty("xyz"[axis].ToString(),axis,
                r=>Tr(r).localPosition,(r,v)=>SetPosition(r,v));
            Method("getPosition",1,(r,a)=>VectorValue(Tr(r).localPosition,Arg(a,0)));
            Setter("setPosition",3,(r,a)=>SetPosition(r,VectorArgs(a,Tr(r).localPosition)));
            Method("getWorldPosition",1,(r,a)=>VectorValue(WorldPosition(r),Arg(a,0)));
            Setter("setWorldPosition",WorldPositionArity,(r,a)=>SetPosition(r,VectorArgs(a,WorldPosition(r)),true));
            Method("getWorldRotation",1,(r,a)=>RotationValue(Tr(r).rotation,Arg(a,0)));
            Setter("setWorldRotation",WorldRotationArity,(r,a)=>SetRotation(r,RotationArgs(a),true));
            Method("getWorldScale",1,(r,a)=>VectorValue(WorldScale(r),Arg(a,0)));
            Setter("setWorldScale",WorldPositionArity,(r,a)=>SetWorldScale(r,VectorArgs(a,WorldScale(r))));
            Method("getWorldMatrix",1,(r,a)=>MatrixValue(WorldMatrix(r),Arg(a,0)));
            Property(nodePrototype,"angle",r=>(double)EulerValue(r).z,(r,v)=>SetEuler(r,new Vector3(0,0,Num(v))));
            Setter("lookAt",2,(r,a)=>{
                var back=WorldPosition(r)-XYZ(Arg(a,0));
                var up=V.IsNullish(Arg(a,1)) ? Vector3.up : XYZ(a[1]);
                if(back.sqrMagnitude>0) SetRotation(r,Quaternion.LookRotation(back,up),true);
            });
            Property(nodePrototype,"right",r=>VectorValue(Tr(r).rotation*Vector3.right));
            Property(nodePrototype,"up",r=>VectorValue(Tr(r).rotation*Vector3.up));
            Property(nodePrototype,"forward",r=>VectorValue(Tr(r).rotation*Vector3.back));
            InstallVersionTransforms();
        }

        static void SetWorldScale(object r,Vector3 desired) {
            var p=Parent(r);
            if(p==null){ SetScale(r,desired); return; }
            var factors=ParentScale(r,p);
            for(int i=0;i<3;i++) desired[i]=factors[i]==0 ? 0 : desired[i]/factors[i];
            SetScale(r,desired);
        }
    }
}
