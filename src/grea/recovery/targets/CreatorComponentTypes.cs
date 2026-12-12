using System;
using System.Collections.Generic;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    internal static class CreatorComponentTypes
    {
        static readonly Dictionary<string,object> classes = new Dictionary<string,object>(StringComparer.Ordinal);
        static readonly Dictionary<object,string> supported = new Dictionary<object,string>();
        static readonly Dictionary<object,string> prototypes = new Dictionary<object,string>();
        static readonly Dictionary<string,Dictionary<string,object>> nativeCallbacks = new Dictionary<string,Dictionary<string,object>>();
        internal static bool Is38 { get; private set; }

        internal static void Install(bool creator38)
        {
            Is38 = creator38;
            classes.Clear();
            supported.Clear();
            prototypes.Clear();
            classes["cc.Component"] = V.Index((object)V.GlobalValue("cc"), "Component");
@@COMPONENT_TYPES@@
            if (creator38) {
                V.BindHostPath("cc.sp", (object)V.GlobalValue("sp"));
                if (HasClass("sp.Skeleton")) V.BindHostPath("cc.internal.SpineSkeleton", classes["sp.Skeleton"]);
                if (HasClass("cc.Button"))
                    V.BindHostPath("cc.Button.EventType", new Record { {"CLICK", "click"} });
                if (HasClass("cc.Toggle"))
                    V.BindHostPath("cc.Toggle.EventType", new Record { {"TOGGLE", "toggle"}, {"CLICK", "click"} });
            }
            if (HasClass("sp.Skeleton")) InstallSpineCacheModes(creator38);
        }

        static void InstallSpineCacheModes(bool creator38)
        {
            var modes = new Record();
            void Add(string name,int value) {
                modes.Add(name,value);
                string index=value.ToString(System.Globalization.CultureInfo.InvariantCulture);
                if (creator38) modes.Add(index,name); else modes.DefineHidden(index,name);
            }
            if (creator38) Add("UNSET",-1);
            Add("REALTIME",0);
            Add("SHARED_CACHE",1);
            Add("PRIVATE_CACHE",2);
            V.BindHostPath("sp.Skeleton.AnimationCacheMode",modes);
            if (creator38) {
                V.BindHostPath("sp.SpineAnimationCacheMode",modes);
                V.BindHostPath("sp.AnimationCacheMode",modes);
            }
        }

        static void Register(string path, string parent, bool attachable, params string[] aliases)
        {
            object baseType = classes[parent];
            bool renderer=path==(Is38 ? "cc.UIRenderer" : "cc.RenderComponent");
            object type = V.BindDeclaredConstructor(path, (r,a) => {
                var result=(object)V.CallFunction(baseType,r,a);
                if(renderer) CreatorCustomGraphic.InitBase(r);
                return result;
            });
            var prototype = (Record)V.Index(type,"prototype");
            object objects=V.GlobalValue("Object");
            V.InvokeMember(objects,"setPrototypeOf",new object[]{type,baseType});
            V.InvokeMember(objects,"setPrototypeOf",new object[]{prototype,(object)V.Index(baseType,"prototype")});
            classes[path] = type;
            if (attachable || renderer) { supported[type] = path;prototypes[prototype] = path; }
            var js = (object)V.Index((object)V.GlobalValue("cc"),"js");
            V.InvokeMember(js,"setClassName",new object[]{path,type});
            foreach (string alias in aliases) {
                classes[alias] = type;
                if (alias.StartsWith("cc.",StringComparison.Ordinal)) V.BindHostPath(alias,type);
            }
        }

        internal static string Name(object value)
        {
            if (value is string key) {
                if (!classes.TryGetValue(key,out value) && !classes.TryGetValue("cc."+key,out value)) return null;
            }
            return value != null && supported.TryGetValue(value,out var name) ? name : null;
        }

        internal static string NativeBase(object cls)
        {
            if(!V.IsCallable(cls))return null;
            object current=V.Index(cls,"prototype");
            object objects=V.GlobalValue("Object");
            while(!V.IsNullish(current)) {
                if(prototypes.TryGetValue(current,out var name))return name;
                current=V.InvokeMember(objects,"getPrototypeOf",new[]{current});
            }
            return null;
        }
        internal static Record Construct(string name) => (Record)V.Construct(classes[name],Array.Empty<object>());
        internal static void CaptureNativeCallbacks()
        {
            nativeCallbacks.Clear();
            var methods = new[] {"__preload", "onLoad", "onEnable", "start", "update", "lateUpdate", "onDisable", "onDestroy"};
            foreach (var pair in supported) {
                var callbacks = new Dictionary<string,object>(StringComparer.Ordinal);
                object prototype = V.Index(pair.Key,"prototype");
                foreach (var method in methods) callbacks[method] = V.Index(prototype,method);
                nativeCallbacks[pair.Value] = callbacks;
            }
        }

        // The Unity component already implements the stock engine lifecycle. A game can
        // install additional callbacks on its prototype or override them on one instance.
        internal static bool UsesNativeCallback(string type,string method,object callback)
            => !(Is38 && type=="cc.UITransform" && (method=="__preload" || method=="onDestroy"))
                && (Is38 || type!="sp.Skeleton" || method!="update")
                && nativeCallbacks.TryGetValue(type,out var methods) && methods.TryGetValue(method,out var original)
                && ReferenceEquals(original,callback);
        internal static object Class(string name) => classes[name];
        internal static bool HasClass(string name) => classes.ContainsKey(name);
    }
}
