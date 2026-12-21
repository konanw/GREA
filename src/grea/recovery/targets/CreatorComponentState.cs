using System;
using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;
using Entry = Grea.SourceSceneLifecycle.Entry;

namespace Grea
{
    public static partial class CreatorComponentState
    {
        internal sealed class State
        {
            internal Entry Entry;
            internal Coroutine AutoScroll;
            internal GameObject ImportOwner;
            internal Component ImportNative;
            internal bool BitmapLabel;
            internal GameObject Owner => ImportOwner ? ImportOwner : Entry?.Owner ? Entry.Owner.gameObject : null;
            internal Component Native => ImportNative ? ImportNative : Entry?.Spec.native as Component;
            internal readonly Dictionary<string,object> Values = new Dictionary<string,object>();
            internal T As<T>() where T : Component => Native as T;
        }

        sealed class Field
        {
            internal string Key, SourceKey;
            internal Func<object> Default;
            internal Action<State,object> Write;
        }

        static readonly System.Runtime.CompilerServices.ConditionalWeakTable<Record,State> states =
            new System.Runtime.CompilerServices.ConditionalWeakTable<Record,State>();
        static readonly Dictionary<string,List<Field>> fields = new Dictionary<string,List<Field>>();
        static Dictionary<string,List<Field>> catalog = fields;
        static bool importing, modernImport;
        static bool Modern => importing ? modernImport : CreatorComponentTypes.Is38;
        static string ownerType;
        static Record prototype;
        internal static State Of(object r) => states.GetValue((Record)r, _ => new State());
        static float F(object v) => (float)V.ToNumber(v);
        static int I(object v) => (int)V.ToNumber(v);
        static object Index(object v,string k) => V.IsNullish(v) ? null : (object)V.Index(v,k);
        static object Arg(object[] a,int i=0) => i<a.Length ? a[i] : (object)V.Undefined;
        static object Undefined => V.Undefined;
        static float Axis(object v,string k) => F(Index(v,k));
        static Record Vector(float x,float y) => new Record {{"x",(double)x},{"y",(double)y}};
        static Record Size(float w,float h) => new Record {{"width",(double)w},{"height",(double)h}};
        static Record RGBA(Color32 c) => new Record {{"r",(int)c.r},{"g",(int)c.g},{"b",(int)c.b},{"a",(int)c.a}};
        static Color32 ColorOf(object v) => new Color32((byte)Axis(v,"r"),(byte)Axis(v,"g"),(byte)Axis(v,"b"),(byte)Axis(v,"a"));
        static T Ensure<T>(GameObject go) where T:Component
        {
            var found=go.GetComponent<T>();
            return found ? found : go.AddComponent<T>();
        }

        static void Family(string name)
        {
            ownerType=name;
            prototype=importing ? null : (Record)V.Index(CreatorComponentTypes.Class(name),"prototype");
            catalog[name]=new List<Field>();
        }

        static void Property(string key,Func<object> defaultValue,Action<State,object> write=null,
                             Func<State,object> read=null,string sourceKey=null)
        {
            var field = new Field {Key=key, SourceKey=sourceKey ?? key, Default=defaultValue, Write=write};
            catalog[ownerType].Add(field);
            if (importing) return;
            object Get(object r) {
                var s=Of(r);
                if (read!=null && s.Native) return read(s);
                if (!s.Values.TryGetValue(key,out var v)) s.Values[key]=v=defaultValue();
                return v;
            }
            void Set(object r,object v) {
                var s=Of(r);
                s.Values[key]=v;
                if (s.Native) write?.Invoke(s,v);
            }
            SourceEngineNodes.Property(prototype,field.SourceKey,Get,Set);
        }

        static void Method(string key,int arity,Func<State,object[],object> action)
        {
            if (!importing) prototype.DefineHidden(key,V.HostFunction(arity,(r,a)=>action(Of(r),a)));
        }

        internal static void Install()
        {
            fields.Clear();
            InstallVisuals();
            InstallControls();
            InstallMedia();
            InstallSortQueue();
        }

        static void InstallSortQueue()
        {
            if (!importing && !CreatorComponentTypes.HasClass("cc.SortOrder")) return;
            Family("cc.SortOrder");
            Property("sortOrder", () => 0, (s,v) => s.As<Creator24SortOrder>().Value = V.ToNumber(v));
        }

#if UNITY_EDITOR
        static readonly Dictionary<bool,Dictionary<string,List<Field>>> importTables = new Dictionary<bool,Dictionary<string,List<Field>>>();
        public static Component ApplyImported(string type,GameObject node,Component component,CreatorAuthored authored)
        {
            if (!component || authored==null) return component;
            bool modern=type.EndsWith("2D",StringComparison.Ordinal);
            if (!importTables.TryGetValue(modern,out var table)) {
                table=new Dictionary<string,List<Field>>();
                importing=true; modernImport=modern; catalog=table;
                try { InstallVisuals(); InstallControls(); InstallMedia(); InstallSortQueue(); }
                finally { importing=false; catalog=fields; }
                importTables.Add(modern,table);
            }
            var state=new State {ImportOwner=node,ImportNative=component};
            authored.Apply((key,value)=>state.Values[key]=value,reference=>reference?.native);
            void Write(string family) {
                if (!table.TryGetValue(family,out var props)) return;
                foreach (var field in props)
                    if(state.Values.TryGetValue(field.Key,out var v) && v!=null) field.Write?.Invoke(state,v);
            }
            if (type=="cc.Toggle") Write("cc.Button");
            Write(type);
            if (IsLabel(type)) BindLabelOutline(state);
            return state.Native;
        }
#endif

        internal static void Attach(Entry entry,Dictionary<string,object> local)
        {
            var state=Of(entry.Value);
            state.Entry=entry;
            string type=entry.NativeKind;
            if (type==null) return;
            bool ownText=type=="cc.RichText" && !(entry.Spec.native as Component) && Array.Exists(entry.Owner.components,other=>other.type=="cc.Label");
            var component=ownText ? AttachOwnRichText(entry.Owner.gameObject) : AttachNative(type,entry.Owner.gameObject,entry.Spec.native as Component);
            if (component) entry.Spec.native=component;
            if (IsLabel(type) && component is UnityEngine.UI.Graphic label) label.color=entry.Owner.sourceColor;
            var authored = new Dictionary<string,object>();
            object Resolve(CreatorAuthored.Reference reference)
            {
                if (reference==null) return null;
                if (!String.IsNullOrEmpty(reference.objectId) && local.TryGetValue(reference.objectId,out var instance)) return instance;
                if (!String.IsNullOrEmpty(reference.assetId)) {
                    int colon=reference.assetId.IndexOf(':');
                    var asset=CreatorAssetPackages.SerializedAsset(reference.assetId.Substring(0,colon),reference.assetId.Substring(colon+1));
                    if(asset!=null)return asset;
                }
                return reference.native ? SourceComponentViews.Reference(reference.native) : null;
            }
            entry.Spec.authored?.Apply((key,val)=>authored[key]=val is CreatorAuthored.Handler[] handlers
                ? CreatorAuthored.BindEvents(handlers,Resolve) : val,Resolve);
            string ownedProperty=entry.Spec.NativeAssetProperty;
            if (ownedProperty!=null && entry.Spec.ReadNativeAsset(ownedProperty,out var nativeAsset))
                state.Values[ownedProperty]=nativeAsset ? SourceComponentViews.NativeFieldReference(nativeAsset,entry.Spec) : null;
            if (type=="cc.Toggle") Apply("cc.Button");
            Apply(type);
            if (IsLabel(type)) BindLabelOutline(state);
            void Apply(string family) {
                if (!fields.TryGetValue(family,out var props)) return;
                foreach (var field in props) {
                    if (field.Key==ownedProperty) continue;
                    // A fixed label font also owns the initial font mode. Other scripted assignments remain live.
                    if (entry.Spec.nativeAssetField==RecoveredSourceNode.Binding.AssetField.Font &&
                        (field.Key=="fontFamily" || field.Key=="useSystemFont")) {
                        state.Values[field.Key]=field.Key=="fontFamily" && authored.TryGetValue(field.Key,out var familyName) ? familyName :
                            field.Key=="fontFamily" ? (object)"Arial" : false;
                        continue;
                    }
                    object v=authored.TryGetValue(field.Key,out var original) ? original :
                        state.Values.TryGetValue(field.Key,out var saved) ? saved : field.Default();
                    state.Values[field.Key]=v;
                    if (state.Native && (ownText || entry.Spec.nativeDefaults || entry.Spec.id.StartsWith("runtime:",StringComparison.Ordinal)))
                        field.Write?.Invoke(state,v);
                }
            }
        }

        internal static void CloneFields(Entry source,Entry copy,Dictionary<object,object> copies)
        {
            void CopyFamily(string family) {
                if (!fields.TryGetValue(family,out var properties)) return;
                foreach (var field in properties) {
                    if (CreatorAuthored.InheritedProperty(family,field.Key)==null) continue;
                    object value=V.Index(source.Value,field.SourceKey);
                    V.WriteProperty(copy.Value,field.SourceKey,SourceEngineNodes.CloneSerializedValue(value,copies));
                }
            }
            if (source.NativeKind==null) return;
            if (source.NativeKind=="cc.Toggle") CopyFamily("cc.Button");
            CopyFamily(source.NativeKind);
        }

        internal static void RestoreInherited(Entry entry,string stored,object value)
        {
            string type=entry.NativeKind;
            if(type==null || !fields.TryGetValue(type,out var properties)) return;
            string key=CreatorAuthored.InheritedProperty(type,stored);
            if (type=="cc.Label" && stored=="_styleFlags") {key="enableBold";value=(I(value)&1)!=0;}
            if(key==null)return;
            var field=properties.Find(f=>f.Key==key);
            if(field==null && type=="cc.Toggle")field=fields["cc.Button"].Find(f=>f.Key==key);
            if(field==null)return;
            var state=Of(entry.Value);
            state.Values[key]=value;
            if(state.Native)field.Write?.Invoke(state,value);
        }

        internal static void AfterAttach(Entry e)
        {
            string type=e.NativeKind;
            if(type==null)return;
            var state=Of(e.Value);
            ControlsAttached(type,state);
            if (type=="sp.Skeleton") {
                if (!Modern) state.As<CreatorSpinePlayback>().UseSourceClock();
                ObserveSpine(state);
            }
            // A render-ready static button is imported with its Selectable disabled; the source state turns it on.
            if(type=="cc.Sprite" || !e.Spec.enabled || e.Spec.native is UnityEngine.UI.Selectable) SourceComponentViews.SetNativeEnabled(e,e.Spec.enabled);
            SourceSceneLifecycle.CollisionAttached?.Invoke(e);
        }

        public static Component AttachNative(string type,GameObject go,Component imported)
        {
            if (type=="cc.UITransform") return go.transform as RectTransform;
            if (type=="cc.Widget") {
                if (imported is NativeRectConstraints || imported is NativeStaticLayoutCompletion) return imported;
                return Ensure<NativeStaticLayoutCompletion>(go);
            }
            if (type=="cc.Animation") return Ensure<CreatorAnimationPlayback>(go);
            // A nested prefab template already carries its node's sort order; adding another duplicates it.
            if (type=="cc.SortOrder") return imported is Creator24SortOrder ? imported : Ensure<Creator24SortOrder>(go);
            if (type=="cc.SortRoot") return Ensure<Creator24SortRoot>(go);
            var visual=Visual(type,go,imported);
            if (visual) return visual;
            var control=Control(type,go,imported);
            return control ? control : Media(type,go,imported);
        }
    }
}
