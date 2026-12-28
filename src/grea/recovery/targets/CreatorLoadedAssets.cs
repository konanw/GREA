using System;
using System.Runtime.CompilerServices;
using UnityEngine;
using Object = UnityEngine.Object;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class CreatorAssetPackages
    {
        static void InitEffect(Record view,string baseline,object body)
        {
            object Field(string key,object fallback) {
                object value=body==null?null:(object)V.Index(body,key);
                return V.IsNullish(value)?fallback:value;
            }
            view.Add("techniques",Field("techniques",new Values()));
            view.Add("shaders",Field("shaders",new Values()));
            if (baseline=="38") {
                view.Add("combinations",Field("combinations",new Values()));
                view.Add("hideInEditor",Field("hideInEditor",false));
            } else {
                view.Add("properties",Field("properties",null));
                view.Add("_effect",null);
            }
        }

        sealed class Handle
        {
            internal Object Asset;
            internal int Count;
            internal bool OwnedTexture, DecodedImage, FlipImage;
            internal Record Implementation;
            internal Texture SourceSampler;
            // The content location the asset was loaded from, and whether the source asset cache holds it there.
            internal string Location;
            internal bool Held;

            internal void ClearSampler()
            {
                if (SourceSampler) Object.Destroy(SourceSampler);
                SourceSampler = null;
            }
        }
        static readonly ConditionalWeakTable<Record,Handle> loaded = new ConditionalWeakTable<Record,Handle>();
        public static void RegisterNativeView(object value, Object asset)
        {
            if (value is Record view && asset) loaded.GetValue(view, _ => new Handle {Asset=asset});
        }
        public static Object Native(object value)
        {
            if (value is Object native) return native;
            if (!(value is Record r) || !loaded.TryGetValue(r, out var h)) return null;
            // A use after the source asset cache let the asset go is what a released asset must not see (F3 resources R3).
            if (h.Location != null) CreatorContent.NoteUse(h.Location);
            return h.Asset;
        }

        // The source asset cache keeps a loaded asset view, or releases it (CreatorAssetLoading's single cache).
        static void HoldView(object value)
        {
            if (value is Record r && loaded.TryGetValue(r, out var h) && !h.Held && h.Location != null) h.Held = CreatorContent.Hold(h.Location);
        }
        static void LetGoView(object value)
        {
            if (!(value is Record r) || !loaded.TryGetValue(r, out var h) || !h.Held) return;
            h.Held = false;
            CreatorContent.LetGo(h.Location);
        }
        public static string ShaderProperty(Material material, string sourceName)
        {
            if (sourceName=="texture" && material.HasProperty("_MainTex")) return "_MainTex";
            string translated="_GreaProperty_"+sourceName;
            return material.HasProperty(translated) ? translated : sourceName;
        }

        public static Texture ShaderTexture(object value)
        {
            if (!(value is Record view) || !loaded.TryGetValue(view, out var handle) ||
                !handle.DecodedImage || handle.FlipImage || !(handle.Asset is Texture2D image))
                return Native(value) as Texture;
            if (!handle.SourceSampler) {
                // Creator uploads the top row of a DOM image first; Unity stores the bottom row first. Imported images
                // are not CPU-readable, so the rows are flipped on the GPU.
                var sampler = new RenderTexture(image.width, image.height, 0, RenderTextureFormat.ARGB32,
                    image.isDataSRGB ? RenderTextureReadWrite.sRGB : RenderTextureReadWrite.Linear) { name = image.name };
                sampler.Create();
                Graphics.Blit(image, sampler, new Vector2(1, -1), new Vector2(0, 1));
                handle.SourceSampler = sampler;
            }
            handle.SourceSampler.filterMode = image.filterMode;
            handle.SourceSampler.wrapModeU = image.wrapModeU;
            handle.SourceSampler.wrapModeV = image.wrapModeV;
            return handle.SourceSampler;
        }
        static object Json(string text) => V.InvokeMember((object)V.GlobalValue("JSON"),"parse",new object[]{text});

        static object PostLoadNative24(object[] args,object resolveType)
        {
            object asset=args.Length>0 ? args[0] : null;
            object assetClass=V.Index((object)V.GlobalValue("cc"),"Asset");
            if (!Native(asset) && !V.InstanceOf(asset,assetClass)) throw V.ThrowError("Error","input is not asset");
            object done=args.Length>1 ? args[args.Length-1] : null;
            var later=V.HostFunction(0,(receiver,unused)=>{
                object error=null;
                try {
                    if (V.Truth((object)V.Index(asset,"_native")) && !V.Truth((object)V.Index(asset,"_nativeAsset"))) {
                        string uuid=V.ToStringValue((object)V.Index(asset,"_uuid"));
                        object options=args.Length>1 && !V.IsCallable(args[1]) ? args[1] : null;
                        string bundle=V.IsNullish(options) ? null : V.ToStringValue((object)V.Index(options,"bundle"));
                        var entry=CreatorAssetIndex.Serialized(bundle,uuid);
                        if (entry==null) throw new InvalidOperationException("No recovered native dependency for "+uuid);
                        object loaded=OpenAsset(entry.bundle,entry.uuid,false,"24",resolveType,null);
                        object payload=V.Index(loaded,"_nativeAsset");
                        if (V.IsNullish(payload)) payload=Native(loaded);
                        if (V.IsNullish(payload)) throw new InvalidOperationException("Missing native payload for "+uuid);
                        if (!V.StrictEqual((object)V.Index(asset,"isValid"),false)) V.WriteProperty(asset,"_nativeAsset",payload);
                    }
                } catch (Exception ex) { error=V.Construct((object)V.GlobalValue("Error"),new object[]{ex.GetBaseException().Message}); }
                if (V.IsCallable(done)) V.CallFunction(done,V.Undefined,error);
                return V.Undefined;
            });
            V.CallFunction((object)V.GlobalValue("setTimeout"),V.Undefined,later,0);
            return V.Undefined;
        }

        static object OpenRemoteBuffer(string url, string resource, object resolveType)
        {
            var data=CreatorContent.Load<TextAsset>(resource);
            if (!data) throw V.ThrowError("Error","Missing captured remote buffer: "+url);
            object ctor=V.CallFunction(resolveType,V.Undefined,"cc.BufferAsset");
            var view=new Record((Record)V.Index(ctor,"prototype"));
            var handle=new Handle {Asset=data,Location=resource}; loaded.Add(view,handle);
            view.Add("_uuid",url);view.Add("uuid",url);view.Add("loaded",true);
            view.Add("_buffer",V.NewArrayBuffer(data.bytes));
            view.Add("__sourceDependencies",new Values());
            SourceEngineNodes.Property(view,"refCount",r=>handle.Count);
            view.Add("addRef",V.HostFunction(0,(r,a)=>{handle.Count++;return r;}));
            view.Add("decRef",V.HostFunction(0,(r,a)=>{if(handle.Count>0)handle.Count--;return r;}));
            return view;
        }

        static object OpenRemoteImage(string kind, string url, object image, object resolveType)
        {
            var texture = OpenTexture(image);
            if (!texture) throw V.ThrowError("Error","Image decoder returned no texture for "+url);
            var ctor = (object)V.CallFunction(resolveType,V.Undefined,kind);
            var value = new Record((Record)V.Index(ctor,"prototype"));
            if(kind=="cc.Texture2D") InitTexture(value,false);
            loaded.Add(value,new Handle{Asset=texture,OwnedTexture=!IsSharedTexture(image),DecodedImage=true});
            value.Add("loaded",true); value.Add("_uuid",url); value.Add("_nativeAsset",image);
            value.Add("width",texture.width); value.Add("height",texture.height);
            return value;
        }

        // Source property values from a Unity material: numbers, colours as 0..255 RGBA, other vectors as x/y/z/w.
        static Record MaterialProps(Material material,string[] colors)
        {
            var props=new Record();
            if (!material) return props;
            var shader=material.shader;
            const string prefix="_GreaProperty_";
            for (int i=0;i<shader.GetPropertyCount();i++) {
                string name=shader.GetPropertyName(i);
                if (!name.StartsWith(prefix,StringComparison.Ordinal)) continue;
                string key=name.Substring(prefix.Length);
                switch (shader.GetPropertyType(i)) {
                    case UnityEngine.Rendering.ShaderPropertyType.Float:
                    case UnityEngine.Rendering.ShaderPropertyType.Range:
                        props.Add(key,(double)material.GetFloat(name));break;
                    case UnityEngine.Rendering.ShaderPropertyType.Int:
                        props.Add(key,(double)material.GetInteger(name));break;
                    case UnityEngine.Rendering.ShaderPropertyType.Vector:
                    case UnityEngine.Rendering.ShaderPropertyType.Color:
                        var v=material.GetVector(name);
                        props.Add(key,colors!=null && Array.IndexOf(colors,key)>=0
                            ? new Record{{"r",Mathf.RoundToInt(v.x*255)},{"g",Mathf.RoundToInt(v.y*255)},{"b",Mathf.RoundToInt(v.z*255)},{"a",Mathf.RoundToInt(v.w*255)}}
                            : new Record{{"x",(double)v.x},{"y",(double)v.y},{"z",(double)v.z},{"w",(double)v.w}});
                        break;
                }
            }
            return props;
        }

        static object OpenAsset(string bundle,string uuid,bool preload,string baseline, object resolveType, object prepared)
        {
            var entry=CreatorAssetIndex.Find(bundle,uuid);
            if (entry==null) throw V.ThrowError("Error","No recovered Unity asset for "+bundle+":"+uuid);
            string storage=entry.storage;
            Object asset;
            if (storage=="texture" || storage=="sprite") {
                asset=CreatorAssetIndex.Image(entry);
                if (preload) return asset;
            } else if (storage=="material") {
                // A Unity material asset; a material on a Creator built-in UI effect is Unity's default and has none.
                asset=String.IsNullOrEmpty(entry.path) ? null : CreatorContent.Load<Material>(entry.path);
                if (!String.IsNullOrEmpty(entry.path) && !asset) throw V.ThrowError("Error","Missing material "+entry.path);
                if (preload) return asset ? (object)asset : V.Undefined;
            } else if (storage=="atlas") {
                // A native atlas asset the full import saved with its frames' Sprites.
                asset=CreatorContent.Load<CreatorNamedSpriteAtlas>(entry.path);
                if (!asset) throw V.ThrowError("Error","Unity sprite atlas has not been imported: "+(entry.path ?? entry.uuid));
                if (preload) return asset;
            } else if (storage=="scene" && entry.path!=null && entry.path.EndsWith(".unity",StringComparison.Ordinal)) {
                // A saved Unity scene is entered by the director; the source only holds a handle to it.
                asset=null;
                if (preload) return entry.path;
            } else if (storage=="native" || storage=="scene") {
                asset=CreatorAssetIndex.Imported(entry);
                if (!asset) throw V.ThrowError("Error","Unity asset has not been imported: "+(entry.path ?? entry.uuid));
                if (preload) return asset;
            } else {
                asset=CreatorAssetIndex.Payload(entry);
                if (preload) return storage=="buffer" ? (object)V.NewArrayBuffer(((TextAsset)asset).bytes) : ((TextAsset)asset).text;
            }
            var ctor=V.CallFunction(resolveType,V.Undefined,entry.kind);
            var view=asset is GameObject go && entry.kind=="cc.Prefab"
                ? SourceEngineNodes.NewPrefabReference(go) : asset is AnimationClip clip ? CreatorAnimationPlayback.ClipView(clip,uuid,name:entry.name,sourceId:entry.bundle+":"+entry.uuid,speed:entry.clipSpeedKnown?entry.clipSpeed:1,eulerPaths:entry.eulerPaths) : new Record((Record)V.Index(ctor,"prototype"));
            var handle=loaded.GetValue(view,r=>new Handle{Asset=asset});
            if (!String.IsNullOrEmpty(entry.path)) handle.Location=entry.path;
            view.Add("_uuid",uuid);view.Add("uuid",uuid);view.Add("_name",entry.name);
            if (entry.kind!="cc.Prefab") view.Add("name",entry.name);
            if (entry.kind=="cc.TTFFont" && asset is Font font) {
                var names = font.fontNames;
                string family=Array.Find(names ?? Array.Empty<string>(),name=>!String.IsNullOrWhiteSpace(name) && !name.Contains("?"));
                view.Add("_fontFamily",family ?? font.name);
                SourceEngineNodes.Property(view,"_nativeAsset",r => V.Index(r,"_fontFamily"),
                    (r,v) => V.WriteProperty(r,"_fontFamily",V.Truth(v) ? v : "Arial"));
                view.Add("loaded",true);
            }
            view.Add("__sourceDependencies",new Values(entry.deps ?? Array.Empty<string>()));
            SourceEngineNodes.Property(view,"refCount",r=>handle.Count);
            view.Add("addRef",V.HostFunction(0,(r,a)=>{handle.Count++;return r;}));
            view.Add("decRef",V.HostFunction(0,(r,a)=>{if(handle.Count>0)handle.Count--;return r;}));
            if (storage=="material") {
                var effectAsset=new Record{{"__uuid__",entry.effect ?? ""}};
                view.Add("_effectAsset",effectAsset);
                view.Add("_effect",new Record{{"_asset",effectAsset}});
                object defines=String.IsNullOrEmpty(entry.definesJson) ? null : Json(entry.definesJson);
                // Source scripts read the authored values back from the Unity material.
                var props=MaterialProps(asset as Material,entry.colorProps);
                if (baseline=="38") {
                    view.Add("_techIdx",entry.technique);
                    view.Add("_defines",V.IsNullish(defines) ? new Values() : defines);
                    view.Add("_states",new Values());
                    view.Add("_props",new Values(new object[]{props}));
                } else {
                    view.Add("_defines",defines);
                    view.Add("_props",props);
                }
                view.Add("__sourceShader",entry.shader ?? "");
                if (asset is Material) view.Add("__sourceMaterial",entry.path);
            }
            if (storage=="json") view.Add("json",Json(((TextAsset)asset).text));
            if (storage=="effect") {
                InitEffect(view,baseline,Json(((TextAsset)asset).text));
                if (entry.techniqueShaders!=null) view.Add("__techniqueShaders",new Values(entry.techniqueShaders));
            }
            if (storage=="text") view.Add("text",((TextAsset)asset).text);
            if (storage=="buffer") {
                object buffer=V.NewArrayBuffer(((TextAsset)asset).bytes);
                view.Add("_buffer",buffer);view.Add("_nativeAsset",buffer);
                if (baseline=="38") view.Add("buffer",V.HostFunction(0,(r,a)=>buffer));
                else view.Add("buffer",buffer);
            }
            if (asset is Texture2D texture) {
                if(entry.kind=="cc.Texture2D") {
                    InitTexture(view,baseline=="38");
                    if (entry.sampler!=null && entry.sampler.Length==6) {
                        string[] names={"_minFilter","_magFilter","_wrapS","_wrapT","_mipFilter","_anisotropy"};
                        for(int i=0;i<names.Length;i++) V.WriteProperty(view,names[i],entry.sampler[i]);
                        ApplySampler(view);
                    }
                    view.Add("loaded",true);
                }
                handle.DecodedImage = storage=="texture";
                view.Add("width",texture.width);view.Add("height",texture.height);}
            if (asset is Sprite sprite) {
                if (!String.IsNullOrEmpty(entry.textureId)) view.Add("__sourceTexture",entry.textureId);
                view.Add("getRect",V.HostFunction(0,(r,a)=>{var area=CreatorAssetIndex.SourceRect(sprite);return new Record{{"x",area.x},{"y",area.y},{"width",area.width},{"height",area.height}};}));
                view.Add("getOriginalSize",V.HostFunction(0,(r,a)=>new Record{{"width",entry.original?.Length==2?entry.original[0]:CreatorAssetIndex.SourceRect(sprite).width},{"height",entry.original?.Length==2?entry.original[1]:CreatorAssetIndex.SourceRect(sprite).height}}));
            }
            if (storage=="scene" && !asset) view.Add("scene",new Record{{"__unityScene",entry.path}});
            if (storage=="scene" && asset is GameObject template) {
                V.DeclareHostPath("cc.Scene");
                view.Add("scene",SourceEngineNodes.NewSceneInstance(template));
            }
            if (storage=="atlas" && asset is CreatorNamedSpriteAtlas atlas) {
                // Source scripts request frames by name; each resolves to its source frame UUID, in source order.
                var frames=new Record();
                foreach (var frame in atlas.frames ?? Array.Empty<CreatorNamedSpriteAtlas.Frame>()) frames.Add(frame.name,frame.sourceUuid);
                view.Add("__sourceFrames",frames);
            }
            return view;
        }
    }
}
