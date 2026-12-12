using System;
using System.Collections.Generic;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        const bool NotifyIdentical=true;
        const int WorldPositionArity=3, WorldRotationArity=4;
        static int flagVersion;
        sealed partial class NativeReference {
            internal int FlagsVersion=-1, ChangedFlags, DirtyFlags=7;
            internal Dictionary<string,object> TransformValues;
        }
        static Matrix4x4 VersionLocalMatrix(object r,Matrix4x4 value) => value;
        static Vector3 ScaleOf(Matrix4x4 m) => new Vector3(((Vector3)m.GetColumn(0)).magnitude*Mathf.Sign(m.determinant),
            ((Vector3)m.GetColumn(1)).magnitude,((Vector3)m.GetColumn(2)).magnitude);
        static Vector3 WorldPosition(object r) => WorldMatrix(r).GetColumn(3);
        static Matrix4x4 ParentPositionMatrix(object r) => WorldMatrix(r);
        static Vector3 WorldScale(object r) => ScaleOf(WorldMatrix(r));
        static Vector3 ParentScale(object r,object p) => ScaleOf(WorldMatrix(p)*Matrix4x4.Rotate(Tr(r).localRotation));
        static int Changed(object r) => Reference(r).FlagsVersion==flagVersion ? Reference(r).ChangedFlags : 0;
        static void Mark(object r,int flag) {
            var s=Reference(r);s.ChangedFlags=Changed(r)|flag;s.FlagsVersion=flagVersion;s.DirtyFlags|=flag;
            foreach(object child in Children(r)) Mark(child,flag|PositionBit);
        }
        static void WorldRead(object r) => Reference(r).DirtyFlags=0;
        static void TransformChanged(object r,int flag) {
            Mark(r,flag);
            var saved=Reference(r).TransformValues;
            if(saved!=null) {
                if((flag&PositionBit)!=0 && saved.TryGetValue("position",out var p))VectorValue(Tr(r).localPosition,p);
                if((flag&RotationBit)!=0 && saved.TryGetValue("rotation",out var q))RotationValue(Tr(r).localRotation,q);
                if((flag&ScaleBit)!=0 && saved.TryGetValue("scale",out var s))VectorValue(Tr(r).localScale,s);
            }
            Emit(r,"transform-changed",flag);
        }
        static void Cached(string name,Func<object,object,object> read,Action<object,object> write=null) {
            Property(nodePrototype,name,r=>{
                var state=Reference(r);
                if(state.TransformValues==null)state.TransformValues=new Dictionary<string,object>();
                state.TransformValues.TryGetValue(name,out var previous);
                var result=read(r,previous);
                state.TransformValues[name]=result;
                return result;
            },write);
        }
        static void InstallVersionTransforms() {
            Property(nodePrototype,"forward",r=>VectorValue(Tr(r).rotation*Vector3.back),(r,v)=>{
                var dir=XYZ(v);if(dir.sqrMagnitude>0)SetRotation(r,Quaternion.LookRotation(-dir,Vector3.up),true);
            });
            Cached("position",(r,o)=>VectorValue(Tr(r).localPosition,o),(r,v)=>SetPosition(r,XYZ(v)));
            Cached("rotation",(r,o)=>RotationValue(Tr(r).localRotation,o),(r,v)=>SetRotation(r,XYZW(v)));
            Cached("scale",(r,o)=>VectorValue(Tr(r).localScale,o),(r,v)=>SetScale(r,XYZ(v)));
            Cached("eulerAngles",(r,o)=>VectorValue(EulerValue(r),o),(r,v)=>SetEuler(r,XYZ(v)));
            Cached("worldPosition",(r,o)=>VectorValue(WorldPosition(r),o),(r,v)=>SetPosition(r,XYZ(v),true));
            Cached("worldRotation",(r,o)=>{WorldMatrix(r);return RotationValue(Tr(r).rotation,o);},(r,v)=>SetRotation(r,XYZW(v),true));
            Cached("worldScale",(r,o)=>VectorValue(WorldScale(r),o),(r,v)=>SetWorldScale(r,XYZ(v)));
            Cached("worldMatrix",(r,o)=>MatrixValue(WorldMatrix(r),o));
            for(int i=0;i<3;i++) AxisProperty("worldPosition"+"XYZ"[i],i,WorldPosition,(r,v)=>SetPosition(r,v,true));
            Setter("setScale",3,(r,a)=>SetScale(r,VectorArgs(a,Tr(r).localScale)));
            Method("getScale",1,(r,a)=>VectorValue(Tr(r).localScale,Arg(a,0)));
            Setter("setRotation",4,(r,a)=>SetRotation(r,RotationArgs(a)));
            Method("getRotation",1,(r,a)=>RotationValue(Tr(r).localRotation,Arg(a,0)));
            Setter("setRotationFromEuler",3,(r,a)=>SetEuler(r,VectorArgs(a,Vector3.zero)));
            Setter("setWorldRotationFromEuler",3,(r,a)=>SetRotation(r,EulerRotation(VectorArgs(a,Vector3.zero)),true));
            Setter("setRTS",3,(r,a)=>{
                int flag=0; var t=Tr(r);
                if(V.Truth(Arg(a,0))){
                    if(V.IsUndefined(Key(a[0],"w")))WriteEuler(r,XYZ(a[0]));
                    else { t.localRotation=XYZW(a[0]);Reference(r).Euler=null; }
                    flag|=RotationBit;
                }
                if(V.Truth(Arg(a,1))){ t.localPosition=XYZ(a[1]);flag|=PositionBit; }
                if(V.Truth(Arg(a,2))){ t.localScale=XYZ(a[2]);flag|=ScaleBit; }
                if(flag!=0)TransformChanged(r,flag);
            });
            var matrixDescriptor=new @@NAMESPACE@@.@@ADAPTER@@Object();
            matrixDescriptor.Add("configurable",true);
            matrixDescriptor.Add("set",V.HostFunction(1,(r,a)=>{
                var m=new Matrix4x4();for(int i=0;i<16;i++)m[i]=Field(a[0],MatrixKey(i));
                var t=Tr(r);t.localPosition=m.GetColumn(3); t.localScale=ScaleOf(m);t.localRotation=m.rotation;
                Reference(r).Euler=null;TransformChanged(r,7);return V.Undefined;
            }));
            V.InvokeMember((object)V.GlobalValue("Object"),"defineProperty",new object[]{nodePrototype,"matrix",matrixDescriptor});
            Method("getWorldRT",1,(r,a)=>MatrixValue(Matrix4x4.TRS(WorldPosition(r),Tr(r).rotation,Vector3.one),Arg(a,0)));
            Method("getWorldRS",1,(r,a)=>{var m=WorldMatrix(r);m.SetColumn(3,new Vector4(0,0,0,1));return MatrixValue(m,Arg(a,0));});
            Method("inverseTransformPoint",2,(r,a)=>VectorValue(WorldMatrix(r).inverse.MultiplyPoint3x4(XYZ(Arg(a,1))),Arg(a,0)));
            Setter("translate",2,(r,a)=>{
                var t=Tr(r);var delta=XYZ(Arg(a,0));var p=Parent(r);
                if(V.StrictEqual(Arg(a,1),1)){
                    if(p!=null){delta=Quaternion.Inverse(Tr(p).rotation)*delta;var scale=WorldScale(r);
                        for(int i=0;i<3;i++)delta[i]/=scale[i];}
                }else delta=t.localRotation*delta;
                SetPosition(r,t.localPosition+delta);
            });
            Setter("rotate",2,(r,a)=>{
                var q=XYZW(Arg(a,0));var t=Tr(r);
                if(V.StrictEqual(Arg(a,1),1))SetRotation(r,q*t.rotation,true);else SetRotation(r,t.localRotation*q);
            });
            Property(nodePrototype,"scene",r=>{for(object p=r;p!=null;p=Parent(p))if(Reference(p).Scene)return p;return null;});
            Property(nodePrototype,"hasChangedFlags",r=>Changed(r),(r,v)=>{var s=Reference(r);s.FlagsVersion=flagVersion;s.ChangedFlags=(int)V.UInt32(v);});
            Method("isTransformDirty",0,(r,a)=>Reference(r).DirtyFlags!=0);
            Setter("updateWorldTransform",0,(r,a)=>WorldMatrix(r));
            Setter("invalidateChildren",1,(r,a)=>Mark(r,(int)V.UInt32(Arg(a,0))));
            V.BindHostPath("cc.Node.resetHasChangedFlags",V.HostFunction(0,(r,a)=>{flagVersion++;return V.Undefined;}));
            V.BindHostPath("cc.Node.EventType.TRANSFORM_CHANGED","transform-changed");
            foreach(var pair in new[]{("LOCAL",0),("WORLD",1)})
                V.BindHostPath("cc.Node.NodeSpace."+pair.Item1,pair.Item2);
            foreach(var pair in new[]{("NONE",0),("POSITION",1),("ROTATION",2),("SCALE",4),("RS",6),("TRS",7),("SKEW",8),("RSS",14),("TRS_MASK",~7)})
                V.BindHostPath("cc.Node.TransformBit."+pair.Item1,pair.Item2);
            V.BindHostPath("cc.Node.TransformDirtyBit",Key(EngineClass("Node"),"TransformBit"));
        }
        public static void EndTransformFrame() { flagVersion++; }
    }
}
