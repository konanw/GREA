using System;
using Function = @@NAMESPACE@@.@@ADAPTER@@Function;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        const double VectorEpsilon = .000001;

        readonly struct VectorComponents
        {
            internal readonly double X, Y, Z;
            internal VectorComponents(double x, double y, double z=0) { X=x; Y=y; Z=z; }

            internal VectorComponents Combine(VectorComponents other, Func<double,double,double> op) =>
                new VectorComponents(op(X,other.X),op(Y,other.Y),op(Z,other.Z));
            internal VectorComponents Map(Func<double,double> op) => new VectorComponents(op(X),op(Y),op(Z));
            internal VectorComponents Scale(double ratio) => new VectorComponents(X*ratio,Y*ratio,Z*ratio);
            internal double Dot(VectorComponents other) => X*other.X+Y*other.Y+Z*other.Z;
            internal double LengthSquared => Dot(this);
            internal VectorComponents Cross(VectorComponents other) =>
                new VectorComponents(Y*other.Z-Z*other.Y,Z*other.X-X*other.Z,X*other.Y-Y*other.X);
        }

        static VectorComponents ReadVector(object value,bool two) => new VectorComponents(
            V.ToNumber(Key(value,"x")),V.ToNumber(Key(value,"y")),two?0:V.ToNumber(Key(value,"z")));

        static object WriteVector(object output,VectorComponents value,bool two)
        {
            object result=ValueOut(output,two?"Vec2":"Vec3");
            V.WriteProperty(result,"x",value.X);
            V.WriteProperty(result,"y",value.Y);
            if(!two) V.WriteProperty(result,"z",value.Z);
            return result;
        }

        static bool NearVector(VectorComponents a,VectorComponents b,double epsilon,bool relative,bool two)
        {
            bool Near(double x,double y) => Math.Abs(x-y)<=epsilon*(relative?Math.Max(1,Math.Max(Math.Abs(x),Math.Abs(y))):1);
            return Near(a.X,b.X) && Near(a.Y,b.Y) && (two || Near(a.Z,b.Z));
        }

        static void InstallVectorMath()
        {
            InstallVectorMath(true);
            InstallVectorMath(false);
        }

        static void InstallVectorMath(bool two)
        {
            var type=(Function)EngineClass(two?"Vec2":"Vec3");
            var prototype=(Record)Key(type,"prototype");
            var statics=type.Properties;
            void Static(string name,int arity,Func<object[],object> run) => InputMethod(statics,name,arity,(r,a)=>run(a));
            void Member(string name,int arity,Func<object,object[],object> run) => InputMethod(prototype,name,arity,run);
            VectorComponents Read(object source) => ReadVector(source,two);
            VectorComponents At(object[] args,int index) => Read(Arg(args,index));
            double Number(object[] args,int index) => V.ToNumber(Arg(args,index));
            double Tolerance(object[] args,int index) => V.IsUndefined(Arg(args,index))?VectorEpsilon:Number(args,index);
            object Write(object output,VectorComponents value) => WriteVector(output,value,two);
            object NormalizeVector(object output,VectorComponents value,bool zeroOut) {
                double norm=value.LengthSquared;
                if(norm>0) return Write(output,value.Scale(1/Math.Sqrt(norm)));
                return zeroOut || V.IsNullish(output)?Write(output,default):output;
            }
            VectorComponents Numbers(object[] args,int start) =>
                new VectorComponents(Number(args,start),Number(args,start+1),two?0:Number(args,start+2));
            double StrictZero(object[] args,int index) => V.IsUndefined(Arg(args,index))?0:Number(args,index);
            Func<double,double,double> add=(a,b)=>a+b, sub=(a,b)=>a-b, multiply=(a,b)=>a*b, divide=(a,b)=>a/b;

            void Binary(string name,Func<double,double,double> op,bool instance=true) {
                Static(name,3,a=>Write(Arg(a,0),At(a,1).Combine(At(a,2),op)));
                if(instance) Member(name,1,(r,a)=>Write(r,Read(r).Combine(At(a,0),op)));
            }
            void StaticMap(string name,Func<double,double> op) => Static(name,2,a=>Write(Arg(a,0), At(a,1).Map(op)));
            void Alias(Record owner,string alias,string name) => owner.DefineHidden(alias,Key(owner,name));

            Static("clone",1,a=>Write(null,At(a,0)));
            Static("copy",2,a=>Write(Arg(a,0),At(a,1)));
            Static("set",two?3:4,a=>Write(Arg(a,0),Numbers(a,1)));
            Member("clone",0,(r,a)=>Write(null,Read(r)));
            Member("set",ModernEvents?two?2:3:1,(r,a)=>Write(r,!ModernEvents || V.IsObject(Arg(a,0))?At(a,0):
                new VectorComponents(StrictZero(a,0),StrictZero(a,1),two?0:StrictZero(a,2))));
            Binary("add",add,ModernEvents);
            Binary("subtract",sub);
            Binary("multiply",multiply);
            Binary("divide",divide,ModernEvents);
            Binary("min",Math.Min,false);
            Binary("max",Math.Max,false);
            StaticMap("ceil",Math.Ceiling);
            StaticMap("floor",Math.Floor);
            StaticMap("round",x=>V.ToNumber(V.InvokeMember((object)V.GlobalValue("Math"),"round",new object[]{x})));
            StaticMap("inverse",x=>1/x);
            StaticMap("inverseSafe",x=>Math.Abs(x)<VectorEpsilon?0:1/x);
            StaticMap("negate",x=>-x);
            Member(ModernEvents?"negative":"negate",0,(r,a)=>Write(r,Read(r).Scale(-1)));
            Static("multiplyScalar",3,a=>Write(Arg(a,0),At(a,1).Scale(Number(a,2))));
            Member("multiplyScalar",1,(r,a)=>Write(r,Read(r).Scale(Number(a,0))));
            Static("scaleAndAdd",4,a=>Write(Arg(a,0),At(a,1).Combine(At(a,2).Scale(Number(a,3)),add)));
            Static("distance",2,a=>Math.Sqrt(At(a,0).Combine(At(a,1),sub).LengthSquared));
            Static("squaredDistance",2,a=>At(a,0).Combine(At(a,1),sub).LengthSquared);
            Static("len",1,a=>Math.Sqrt(At(a,0).LengthSquared));
            Static("lengthSqr",1,a=>At(a,0).LengthSquared);
            Member(ModernEvents?"length":"len",0,(r,a)=>Math.Sqrt(Read(r).LengthSquared));
            Member("lengthSqr",0,(r,a)=>Read(r).LengthSquared);
            Static("dot",2,a=>At(a,0).Dot(At(a,1)));
            Member("dot",1,(r,a)=>Read(r).Dot(At(a,0)));
            Static("cross",ModernEvents && two?2:3,a=>{
                if(ModernEvents && two && !V.InstanceOf(Arg(a,0),EngineClass("Vec3"))) return At(a,0).Cross(At(a,1)).Z;
                return WriteVector(Arg(a,0),At(a,1).Cross(At(a,2)),false);
            });
            Member("cross",two || ModernEvents?1:2,(r,a)=>{
                var result=Read(r).Cross(At(a,0));
                return two?(object)result.Z:Write(ModernEvents?r:Arg(a,1),result);
            });
            Static("lerp",4,a=>{
                var start=At(a,1);
                return Write(Arg(a,0),start.Combine(At(a,2).Combine(start,sub).Scale(Number(a,3)),add));
            });
            Member("lerp",ModernEvents?2:3,(r,a)=>{
                var start=Read(r);
                return Write(ModernEvents?r:Arg(a,2),start.Combine(At(a,0).Combine(start,sub).Scale(Number(a,1)),add));
            });
            Static("normalize",2,a=>NormalizeVector(Arg(a,0),At(a,1),ModernEvents));
            Member("normalize",ModernEvents?0:1,(r,a)=>NormalizeVector(ModernEvents?r:Arg(a,0),Read(r),!ModernEvents && two));
            bool Equal(object left,object right) => V.StrictEqual(Key(left,"x"),Key(right,"x")) &&
                V.StrictEqual(Key(left,"y"),Key(right,"y")) && (two || V.StrictEqual(Key(left,"z"),Key(right,"z")));
            Static("strictEquals",2,a=>Equal(Arg(a,0),Arg(a,1)));
            Static("equals",2,a=>NearVector(At(a,0),At(a,1),Tolerance(a,2),true,two));
            Member("equals",1,(r,a)=>ModernEvents?NearVector(Read(r),At(a,0),Tolerance(a,1),true,two):
                V.Truth(Arg(a,0)) && Equal(r,a[0]));
            Member("clampf",2,(r,a)=>Write(r,Read(r).Combine(At(a,0),Math.Max).Combine(At(a,1),Math.Min)));

            if(ModernEvents) {
                Member("strictEquals",1,(r,a)=>Equal(r,Arg(a,0)));
                foreach(var (name,op) in new (string,Func<double,double,double>)[]{("add",add),("subtract",sub),("multiply",multiply),("divide",divide)})
                    Member(name+(two?"2f":"3f"),two?2:3,(r,a)=>Write(r,Read(r).Combine(Numbers(a,0),op)));
            } else {
                foreach(var (alias,name) in new[]{("sub","subtract"),("mul","multiply"),("scale","multiplyScalar"),("div","divide"),("mag","len"),("squaredMagnitude","lengthSqr")})
                    Alias(statics,alias,name);
                foreach(var (alias,name) in new[]{("subSelf","subtract"),("mulSelf","multiplyScalar"),("scaleSelf","multiply"),("negSelf","negate"),("mag","len"),("magSqr","lengthSqr")})
                    Alias(prototype,alias,name);
                Member("add",2,(r,a)=>Write(Arg(a,1),Read(r).Combine(At(a,0),add)));
                Member("addSelf",1,(r,a)=>Write(r,Read(r).Combine(At(a,0),add)));
                Member("sub",2,(r,a)=>Write(Arg(a,1),Read(r).Combine(At(a,0),sub)));
                Member("scale",2,(r,a)=>Write(Arg(a,1),Read(r).Combine(At(a,0),multiply)));
                Member("mul",2,(r,a)=>Write(Arg(a,1),Read(r).Scale(Number(a,0))));
                Member("div",2,(r,a)=>Write(Arg(a,1),Read(r).Scale(1/Number(a,0))));
                Member("divide",1,(r,a)=>Write(r,Read(r).Scale(1/Number(a,0))));
                Alias(prototype,"divSelf","divide");
                Member("neg",1,(r,a)=>Write(Arg(a,0),Read(r).Scale(-1)));
                Member("normalizeSelf",0,(r,a)=>NormalizeVector(r,Read(r),false));
                Member("fuzzyEquals",2,(r,a)=>NearVector(Read(r),At(a,0),Number(a,1),false,two));
                Member("maxAxis",0,(r,a)=>{var v=Read(r);return two?Math.Max(v.X,v.Y):Math.Max(Math.Max(v.X,v.Y),v.Z);});
            }
        }
    }
}
