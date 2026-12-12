using System;
using System.Collections;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        static object HandlerClass => Key(EngineClass("Component"),"EventHandler");
        static object Registered(string method,object key) =>
            (object)V.InvokeMember(EngineClass("js"),method,new[]{key});

        static void MigrateHandlerName(object handler)
        {
            if(V.Truth(Key(handler,"_componentId")))return;
            object type=Registered("getClassByName",Key(handler,"component"));
            V.WriteProperty(handler,"_componentId",Registered("_getClassId",type));
            V.WriteProperty(handler,"component","");
        }

        static void EmitHandler(object handler, object args)
        {
            object target=Key(handler,"target");
            if(!V.Truth(IsValid(target,false)))return;
            MigrateHandlerName(handler);
            object id=Key(handler,"_componentId");
            if(!V.Truth(id))return;
            object type=Registered("_getClassById",id);
            object receiver=V.InvokeMember(target,"getComponent",new[]{V.IsNullish(type)?id:type});
            if(!V.Truth(IsValid(receiver,false)))return;
            object callback=Key(receiver,V.ToStringValue(Key(handler,"handler")));
            if(!V.IsCallable(callback))return;
            object custom=Key(handler,"customEventData");
            if(!V.IsNullish(custom) && !V.StrictEqual(custom,"")) {
                args=V.InvokeMember(args,"slice",Array.Empty<object>());
                V.InvokeMember(args,"push",new[]{custom});
            }
            V.InvokeMember(callback,"apply",new[]{receiver,args});
        }

        public static object AuthoredComponentEvent(object target,object component,object method,object data)
        {
            object handler=V.Construct(HandlerClass,Array.Empty<object>());
            V.WriteProperty(handler,"target",target);
            V.WriteProperty(handler,"_componentId",component);
            V.WriteProperty(handler,"handler",method);
            V.WriteProperty(handler,"customEventData",data);
            return handler;
        }

        public static void EmitControlEvents(IList handlers,object argument)
        {
            var args=new Values{argument};
            for(int i=0,count=handlers.Count;i<count && i<handlers.Count;i++) {
                object h=handlers[i];
                if(V.InstanceOf(h,HandlerClass)) V.InvokeMember(h,"emit",new object[]{args});
                else if(V.IsObject(h)) {
                    // Early exported controls and source-written arrays also contain plain field records.
                    object id=Key(h,"_componentId");
                    object typed=AuthoredComponentEvent(Key(h,"target"),V.Truth(id)?id:Key(h,"component"),Key(h,"handler"),Key(h,"customEventData"));
                    V.WriteProperty(typed,"component",Key(h,"component"));
                    EmitHandler(typed,args);
                }
            }
        }

        static void InstallComponentEvents()
        {
            if(ModernEvents) {
                V.BindHostPath("cc.js.getClassId",Key(EngineClass("js"),"_getClassId"));
                V.BindHostPath("cc.js.getClassById",Key(EngineClass("js"),"_getClassById"));
            }
            string path=ComponentEventPath;
            object cls=V.BindDeclaredConstructor(path,(r,a)=>{
                V.WriteProperty(r,"target",null);
                foreach(string key in new[]{"component","_componentId","handler","customEventData"})V.WriteProperty(r,key,"");
                return V.Undefined;
            });
            V.BindHostPath("cc.Component.EventHandler",cls);
            V.InvokeMember(EngineClass("js"),"setClassName",new[]{(object)"cc.ClickEvent",cls});
            var proto=(Record)Key(cls,"prototype");
            proto.DefineHidden("_compName2Id",V.HostFunction(1,(r,a)=>Registered("_getClassId",Registered("getClassByName",Arg(a,0)))));
            proto.DefineHidden("_compId2Name",V.HostFunction(1,(r,a)=>Registered("getClassName",Registered("_getClassById",Arg(a,0)))));
            proto.DefineHidden("_genCompIdIfNeeded",V.HostFunction(0,(r,a)=>{MigrateHandlerName(r);return V.Undefined;}));
            Property(proto,"_componentName",r=>{
                MigrateHandlerName(r);
                return Registered("getClassName",Registered("_getClassById",Key(r,"_componentId")));
            },(r,v)=>V.WriteProperty(r,"_componentId",Registered("_getClassId",Registered("getClassByName",v))));
            proto.DefineHidden("emit",V.HostFunction(1,(r,a)=>{EmitHandler(r,Arg(a,0));return V.Undefined;}));
            V.BindHostPath(path+".emitEvents",V.HostFunction(1,(r,a)=>{
                if(Arg(a,0) is IList handlers) {
                    var args=new Values();
                    for(int i=1;i<a.Length;i++)args.Add(a[i]);
                    for(int i=0,count=handlers.Count;i<count && i<handlers.Count;i++) {
                        object h=handlers[i];
                        if(V.InstanceOf(h,HandlerClass))V.InvokeMember(h,"emit",new object[]{args});
                    }
                }
                return V.Undefined;
            }));
        }
    }
}
