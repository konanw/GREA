using System;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        const bool NotifyIdentical=false;
        static void WorldRead(object r) { }
        const int WorldPositionArity=1, WorldRotationArity=1;
        public static Func<GameObject,bool> Is3DNode;
        static Vector3 WorldPosition(object r) => Tr(r).position;
        static Matrix4x4 ParentPositionMatrix(object r) => Tr(r).localToWorldMatrix;
        static Vector3 WorldScale(object r) {
            var scale=Tr(r).localScale;
            for(object p=Parent(r);p!=null;p=Parent(p)) scale=Vector3.Scale(scale,Tr(p).localScale);
            return scale;
        }
        static Vector3 ParentScale(object r,object p) => WorldScale(p);
        public static Func<GameObject,Vector2> ImportedSkew;
        sealed partial class NativeReference {
            internal Vector2? Skew;
            internal object SourceLocalMatrix, SourceWorldMatrix, SourceAnchor;
        }

        static object RefreshLocal24(object r)
        {
            var state=Reference(r);
            return state.SourceLocalMatrix=MatrixValue(LocalMatrix(r),state.SourceLocalMatrix);
        }

        static Matrix4x4 RefreshWorld24(object r)
        {
            var state=Reference(r);
            var local=LocalMatrix(r);
            state.SourceLocalMatrix=MatrixValue(local,state.SourceLocalMatrix);
            object parent=Parent(r);
            var world=parent==null?local:RefreshWorld24(parent)*local;
            state.SourceWorldMatrix=MatrixValue(world,state.SourceWorldMatrix);
            return world;
        }

        static object RefreshAnchor24(object r)
        {
            var state=Reference(r);
            return state.SourceAnchor=VectorValue(RectOf(r).pivot,state.SourceAnchor,true);
        }
        static Vector2 Skew(object r) => Reference(r).Skew ?? ImportedSkew?.Invoke(NativeNode(r)) ?? Vector2.zero;
        static Matrix4x4 VersionLocalMatrix(object r,Matrix4x4 value) {
            if (Is3DNode?.Invoke(NativeNode(r)) != true) {
                var t=Tr(r);var p=t.localPosition;var scale=t.localScale;
                float angle=Reference(r).Euler.HasValue && Reference(r).EulerRotation.Equals(t.localRotation)
                    ? Reference(r).Euler.Value.z : 2*Mathf.Atan2(t.localRotation.z,t.localRotation.w)*Mathf.Rad2Deg;
                value=Matrix4x4.TRS(new Vector3(p.x,p.y,0),Quaternion.AngleAxis(angle,Vector3.forward),new Vector3(scale.x,scale.y,1));
            }
            var skew=Skew(r);if(skew.Equals(Vector2.zero))return value;
            float x=Mathf.Tan(skew.x*Mathf.Deg2Rad), y=Mathf.Tan(skew.y*Mathf.Deg2Rad);
            float a=value.m00,b=value.m10,c=value.m01,d=value.m11;
            value.m00=a+c*y; value.m10=b+d*y; value.m01=c+a*x; value.m11=d+b*x;
            return value;
        }
        static void TransformChanged(object r,int flag) =>
            Emit(r,flag==PositionBit ? "position-changed" : flag==ScaleBit ? "scale-changed" : "rotation-changed");
        static RectTransform RectOf(object r) => (RectTransform)Tr(r);
        static object SizeValue(Vector2 value) =>
            (object)V.Construct(EngineClass("Size"),new object[]{(double)value.x,(double)value.y});
        static object RectValue(Rect value) => (object)V.Construct(EngineClass("Rect"),
            new object[]{(double)value.x,(double)value.y,(double)value.width,(double)value.height});
        static void Size(object r,Vector2 value) {
            var t=RectOf(r); if(t.rect.size.Equals(value))return;
            t.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal,value.x);
            t.SetSizeWithCurrentAnchors(RectTransform.Axis.Vertical,value.y);
            Emit(r,"size-changed");
        }
        static void Anchor(object r,Vector2 value) {
            var t=RectOf(r); if(t.pivot.Equals(value))return;
            var position=t.localPosition;
            t.pivot=value; t.localPosition=position;
            if(Reference(r).SourceAnchor!=null)RefreshAnchor24(r);
            Emit(r,"anchor-changed");
        }
        static Vector2 Pair(object[] a,string x,string y) => V.IsObject(Arg(a,0))
            ? new Vector2(Field(a[0],x),Field(a[0],y)) : new Vector2(Num(Arg(a,0)),Num(Arg(a,1)));
        static object ConvertPoint(object r,object point,object output,bool world,bool ar) {
            var t=RectOf(r);
            var offset=(Vector3)Vector2.Scale(t.pivot,t.rect.size);
            var matrix=WorldMatrix(r);
            bool two=!ar || V.InstanceOf(point,EngineClass("Vec2"));
            var v=XYZ(point); if(two)v.z=0;
            var converted=world ? matrix.MultiplyPoint3x4(ar ? v : v-offset)
                : matrix.inverse.MultiplyPoint3x4(v)+(ar ? Vector3.zero : offset);
            return VectorValue(converted,output,two);
        }
        static Rect Box(object r,Matrix4x4 matrix) {
            var rect=RectOf(r).rect;
            Vector2 min=matrix.MultiplyPoint3x4(rect.min),max=min;
            void Include(Vector2 point) {
                Vector2 p=matrix.MultiplyPoint3x4(point); min=Vector2.Min(min,p);max=Vector2.Max(max,p);
            }
            Include(rect.max);Include(new Vector2(rect.xMin,rect.yMax));Include(new Vector2(rect.xMax,rect.yMin));
            return Rect.MinMaxRect(min.x,min.y,max.x,max.y);
        }
        static Rect BoxTree(object r,Matrix4x4 matrix) {
            Rect box=Box(r,matrix);
            foreach(object child in Children(r)) if(NativeNode(child).activeSelf) {
                var other=BoxTree(child,matrix*LocalMatrix(child));box.min=Vector2.Min(box.min,other.min);box.max=Vector2.Max(box.max,other.max);
            }
            return box;
        }
        static object Affine(object r,object output,bool world,bool shifted,bool inverse) {
            var matrix=world ? WorldMatrix(r) : LocalMatrix(r);
            if(shifted)matrix*=Matrix4x4.Translate(RectOf(r).rect.min);
            if(inverse)matrix=matrix.inverse;
            object result=V.IsNullish(output) ? new @@NAMESPACE@@.@@ADAPTER@@Object() : output;
            foreach(var pair in new[]{("a",0),("b",1),("c",4),("d",5),("tx",12),("ty",13)})
                V.WriteProperty(result,pair.Item1,(double)matrix[pair.Item2]);
            return result;
        }
        static void InstallVersionTransforms() {
            Property(nodePrototype,"position",r=>VectorValue(Tr(r).localPosition),(r,v)=>SetPosition(r,VectorArgs(new[]{v},Tr(r).localPosition)));
            Property(nodePrototype,"scale",r=>(double)Tr(r).localScale.x,(r,v)=>SetScale(r,VectorArgs(new[]{v},Tr(r).localScale,true)));
            for(int i=0;i<3;i++) AxisProperty("scale"+"XYZ"[i],i,r=>Tr(r).localScale,SetScale);
            Property(nodePrototype,"eulerAngles",r=>VectorValue(EulerValue(r)),(r,v)=>SetEuler(r,XYZ(v)));
            Property(nodePrototype,"rotation",r=>-(double)EulerValue(r).z,(r,v)=>SetEuler(r,new Vector3(0,0,-Num(v))));
            Property(nodePrototype,"quat",r=>RotationValue(Tr(r).localRotation),(r,v)=>SetRotation(r,XYZW(v)));
            Method("getScale",1,(r,a)=>V.IsUndefined(Arg(a,0)) ? (object)(double)Tr(r).localScale.x : VectorValue(Tr(r).localScale,a[0]));
            Setter("setScale",3,(r,a)=>SetScale(r,VectorArgs(a,Tr(r).localScale,true)));
            Method("getRotation",1,(r,a)=>V.InstanceOf(Arg(a,0),EngineClass("Quat")) ? RotationValue(Tr(r).localRotation,a[0]) : (object)(-(double)EulerValue(r).z));
            Setter("setRotation",4,(r,a)=>{ if(!V.IsObject(Arg(a,0)) && V.IsUndefined(Arg(a,1)))SetEuler(r,new Vector3(0,0,-Num(a[0])));else SetRotation(r,RotationArgs(a)); });
            for(int axis=0;axis<2;axis++) {
                int i=axis;
                Property(nodePrototype,"skew"+"XY"[i],r=>(double)Skew(r)[i],(r,v)=>{
                    var skew=Skew(r);skew[i]=Num(v);Reference(r).Skew=skew;
                });
                Property(nodePrototype,"rotation"+"XY"[i],r=>(double)EulerValue(r)[i],(r,v)=>{
                    var angles=EulerValue(r);angles[i]=Num(v);
                    if(angles.x==angles.y){
                        var t=Tr(r);t.localRotation=Quaternion.AngleAxis(-angles.x,Vector3.forward);
                        Reference(r).Euler=angles;Reference(r).EulerRotation=t.localRotation;TransformChanged(r,RotationBit);
                    }else SetEuler(r,new Vector3(angles.x,angles.y,0));
                });
                Property(nodePrototype,i==0 ? "width" : "height",r=>(double)RectOf(r).rect.size[i],(r,v)=>{
                    var size=RectOf(r).rect.size;size[i]=Num(v);Size(r,size);
                });
                Property(nodePrototype,i==0 ? "anchorX" : "anchorY",r=>(double)RectOf(r).pivot[i],(r,v)=>{
                    var anchor=RectOf(r).pivot;anchor[i]=Num(v);Anchor(r,anchor);
                });
            }
            Method("getContentSize",0,(r,a)=>SizeValue(RectOf(r).rect.size));
            Setter("setContentSize",2,(r,a)=>Size(r,Pair(a,"width","height")));
            Method("getAnchorPoint",0,(r,a)=>VectorValue(RectOf(r).pivot,null,true));
            Setter("setAnchorPoint",2,(r,a)=>Anchor(r,Pair(a,"x","y")));
            Method("getLocalMatrix",1,(r,a)=> {
                var local=LocalMatrix(r);
                var state=Reference(r);
                state.SourceLocalMatrix=MatrixValue(local,state.SourceLocalMatrix);
                return MatrixValue(local,Arg(a,0));
            });
            Method("getWorldMatrix",1,(r,a)=>MatrixValue(RefreshWorld24(r),Arg(a,0)));
            Setter("_updateLocalMatrix",0,(r,a)=>RefreshLocal24(r));
            Setter("_calculWorldMatrix",0,(r,a)=>RefreshWorld24(r));
            Setter("_updateWorldMatrix",0,(r,a)=>RefreshWorld24(r));
            Property(nodePrototype,"_matrix",RefreshLocal24);
            Property(nodePrototype,"_worldMatrix",r=> {RefreshWorld24(r);return Reference(r).SourceWorldMatrix;});
            Property(nodePrototype,"_anchorPoint",RefreshAnchor24);
            Property(nodePrototype,"_contentSize",r=>SizeValue(RectOf(r).rect.size));
            foreach(bool world in new[]{false,true}) foreach(bool ar in new[]{false,true})
                Method("convertTo"+(world?"World":"Node")+"Space"+(ar?"AR":""),ar?2:1,(r,a)=>ConvertPoint(r,Arg(a,0),Arg(a,1),world,ar));
            foreach(bool ar in new[]{false,true})
                Method("convertTouchToNodeSpace"+(ar?"AR":""),1,(r,a)=>ConvertPoint(r,(object)V.InvokeMember(Arg(a,0),"getLocation",Array.Empty<object>()),null,false,ar));
            foreach(bool world in new[]{false,true}) {
                string target=world?"World":"Parent";
                Method("getNodeTo"+target+"Transform",1,(r,a)=>Affine(r,Arg(a,0),world,true,false));
                Method("getNodeTo"+target+"TransformAR",1,(r,a)=>Affine(r,Arg(a,0),world,false,false));
                Method("get"+target+"ToNodeTransform",1,(r,a)=>Affine(r,Arg(a,0),world,false,true));
            }
            Method("getBoundingBox",0,(r,a)=>RectValue(Box(r,LocalMatrix(r))));
            Method("getBoundingBoxToWorld",0,(r,a)=>RectValue(Parent(r)==null?Box(r,LocalMatrix(r)):BoxTree(r,WorldMatrix(r))));
            foreach(string change in new[]{"position","scale","rotation","anchor","size"})
                V.BindHostPath("cc.Node.EventType."+change.ToUpperInvariant()+"_CHANGED",change+"-changed");
        }
    }
}
