using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;

namespace Grea
{
    [Serializable]
    public abstract class CreatorAuthored
    {
        [Serializable] public sealed class Reference
        {
            public string assetId, objectId;
            public UnityEngine.Object native;
        }
        [Serializable] public sealed class Dimensions { public float width,height; }
        [Serializable] public sealed class Handler { public Reference target; public string component,handler,data; }

        internal static string InheritedProperty(string type,string stored)
        {
            switch(type) {
@@INHERITED_STORAGE@@
                default:return null;
            }
        }
        internal abstract void Apply(Action<string,object> put,Func<Reference,object> resolve);
        internal virtual IEnumerable<Reference> References() {yield break;}
#if UNITY_EDITOR
        public static CreatorAuthored Import(string type,string json,Func<string,UnityEngine.Object> lookup)
        {
            if(String.IsNullOrEmpty(json))return null;
            Type settings;
            switch(type) {
@@SEED_TYPES@@
                default:return null;
            }
            var authored=(CreatorAuthored)JsonUtility.FromJson(json,settings);
            foreach(var reference in authored.References()) {
                var id=String.IsNullOrEmpty(reference?.objectId) ? reference?.assetId : reference.objectId;
                if(!String.IsNullOrEmpty(id))reference.native=lookup(id);
            }
            return authored;
        }
#endif
        protected static object Vec(Vector2 v)=>new Record{{"x",(double)v.x},{"y",(double)v.y}};
        protected static object ColorValue(Color32 v)=>new Record{{"r",(int)v.r},{"g",(int)v.g},{"b",(int)v.b},{"a",(int)v.a}};
        protected static object SizeValue(Dimensions v)=>new Record{{"width",(double)v.width},{"height",(double)v.height}};
        internal static object BindEvents(Handler[] items,Func<Reference,object> resolve)
        {
            var result=new Values();
            foreach(var h in items)
                result.Add(SourceEngineNodes.AuthoredComponentEvent(resolve(h.target),h.component,h.handler,h.data));
            return result;
        }

@@SEED_CLASSES@@
    }
}
