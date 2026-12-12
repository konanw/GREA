using System;
using System.Collections.Generic;
using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class CreatorAssetPackages
    {
        // Package settings and per-bundle manifests are the source asset manager's configuration.
        static string ReadResource(string key)
        {
            var data = CreatorContent.Load<TextAsset>(key == "catalog"
                ? CreatorContent.PackageConfig + "PackageSettings.json"
                : CreatorContent.PackageConfig + "Bundles/" + key + ".json");
            if (!data) throw V.ThrowError("Error", "Missing exported Creator bundle configuration " + key);
            return data.text;
        }

        // Image conversion runs on Unity's main thread. Retain the original encoded image in the
        // source value and release the temporary native texture after reading its decoded dimensions.
        sealed class ImageData
        {
            internal byte[] Bytes;
            // A captured image the export imported as a texture; shared, never destroyed by its users.
            internal Texture2D Native;
        }

        public static bool IsSharedTexture(object image) => (image as Record)?.Slot is ImageData data && data.Native;

        public static Texture2D OpenTexture(object image)
        {
            if (!((image as Record)?.Slot is ImageData data)) return null;
            if (data.Native) return data.Native;
            var texture = new Texture2D(2,2,TextureFormat.RGBA32,false);
            if (ImageConversion.LoadImage(texture,data.Bytes,false)) return texture;
            UnityEngine.Object.Destroy(texture);
            throw V.ThrowError("Error","Unsupported or corrupt captured image");
        }

        static object DecodeImage(Record image, object urlValue, object resource)
        {
            string url = V.ToStringValue(urlValue);
            byte[] bytes = null;
            Texture2D native = null;
            if (url.StartsWith("data:",StringComparison.OrdinalIgnoreCase)) {
                int comma = url.IndexOf(',');
                string header = comma < 0 ? "" : url.Substring(0,comma).ToLowerInvariant();
                if (header != "data:image/png;base64" && header != "data:image/jpeg;base64")
                    throw V.ThrowError("Error","Unsupported image data URL");
                try { bytes = Convert.FromBase64String(url.Substring(comma+1)); }
                catch (FormatException) { throw V.ThrowError("Error","Invalid base64 image"); }
            } else {
                if (!(resource is string path)) throw V.ThrowError("Error","Image unavailable in source package: " + url);
                native = CreatorContent.Load<Texture2D>(path);
                if (!native) throw V.ThrowError("Error","Missing captured image " + path);
            }
            image.Slot = new ImageData { Bytes = bytes, Native = native };
            var texture = OpenTexture(image);
            try {
                image.Add("width",texture.width); image.Add("naturalWidth",texture.width);
                image.Add("height",texture.height); image.Add("naturalHeight",texture.height);
                image.Add("src",url); image.Add("complete",true);
            } finally { if (!native) UnityEngine.Object.Destroy(texture); }
            return image;
        }

        static Func<string,string,object> serialized;
        static readonly Queue<(int frame, object callback)> completionQueue = new Queue<(int,object)>();

        public static void AdvanceCompletions()
        {
            // A completed load may instantiate something whose start callback must run before a
            // subsequent load completes. Source timers can otherwise drain the whole chain in one frame.
            while (completionQueue.Count != 0 && completionQueue.Peek().frame != Time.frameCount) {
                var completion = completionQueue.Dequeue();
                try { V.CallFunction(completion.callback, V.Undefined); }
                catch (Exception error) { V.LogSink("error", V.DescribeThrown((object)V.Caught(error))); }
                V.RunJobs();
            }
            CreatorContent.Advance();
        }

        public static object SerializedAsset(string bundle,string uuid) => serialized?.Invoke(bundle,uuid);
        public static void Open(string baseline, @@NAMESPACE@@.@@PROFILE@@ profile, Func<string,object> runScript)
        {
            completionQueue.Clear();
            object cc = V.GlobalValue("cc");
            V.DeclareHostPath("cc.loader.loadRes",true);
            RenderClass("cc.EffectAsset","cc.Asset",(receiver,args)=>{
                InitEffect((Record)receiver,baseline,null);
                if (baseline=="38" && args.Length>0 && args[0] is string name) {
                    ((Record)receiver).Add("name",name);((Record)receiver).Add("_name",name);
                }
                return receiver;
            });
            if (baseline=="38") {
                var bufferType=RenderClass("cc.BufferAsset","cc.Asset",(receiver,args)=>{
                    V.WriteProperty(receiver,"_buffer",null); return receiver;
                });
                bufferType.DefineHidden("buffer",V.HostFunction(0,(receiver,args)=>V.Index(receiver,"_buffer")));
                SourceEngineNodes.Property(bufferType,"_nativeAsset",receiver=>V.Index(receiver,"_buffer"),(receiver,value)=>{
                    object arrayBuffer=V.GlobalValue("ArrayBuffer");
                    V.WriteProperty(receiver,"_buffer",V.InstanceOf(value,arrayBuffer)?value:(object)V.Index(value,"buffer"));
                });
            }
            V.DeclareHostPath("cc.AssetManager");
            V.DeclareHostPath("cc.assetManager.downloader.register",true);
            V.DeclareHostPath("cc.assetManager.parser.register",true);
            V.DeclareHostPath("cc.assetManager.factory.register",true);
            object manager = V.Index(cc,"assetManager");
            object downloader = V.Index(manager,"downloader");
            object manifest = V.InvokeMember((object)V.GlobalValue("JSON"),"parse",new object[]{ReadResource("catalog")});
            if (baseline == "24") {
                object groups = V.Index(manifest,"groups");
                V.BindHostPath("cc.game.groupList", V.IsNullish(groups) ? new @@NAMESPACE@@.@@ADAPTER@@Array() : groups);
                object matrix = V.Index(manifest,"collisionMatrix");
                V.BindHostPath("cc.game.collisionMatrix", V.IsNullish(matrix) ? null : matrix);
            }
            object resolveType = V.HostFunction(1,(r,a) => {
                string name = V.ToStringValue(a[0]);
                var registered = profile.ComponentScript(name);
                if (registered != null) return registered.Class;
                var parts = name.Split('.');
                if (parts.Length != 2 || (parts[0] != "cc" && parts[0] != "sp" && parts[0] != "dragonBones"))
                    return V.Undefined;
                V.DeclareHostPath(name);
                return (object)V.Index((object)V.GlobalValue(parts[0]),parts[1]);
            });
            var cache=new System.Collections.Generic.Dictionary<string,object>();
            if (baseline=="24")
                V.BindHostPath("cc.assetManager.postLoadNative",V.HostFunction(3,(r,args)=>PostLoadNative24(args,resolveType)));
            serialized=(bundle,uuid)=>{
                var entry=CreatorAssetIndex.Serialized(bundle,uuid);
                if (entry==null) return null;
                string key=entry.bundle+":"+entry.uuid;
                if (cache.TryGetValue(key,out var existing)) return existing;
                var value=OpenAsset(entry.bundle,entry.uuid,false,baseline,resolveType,null);
                cache[key]=value;
                return value;
            };
            V.CallFunction((object)V.RequireModule("grea/creator-assets",null), V.Undefined, cc, manager, downloader,
                (object)V.Index(cc,"AssetManager"), (object)V.RequireModule("grea/creator" + baseline + "/assets",null),
                manifest,(object)V.HostFunction(1,(r,a) => ReadResource(V.ToStringValue(a[0]))),resolveType,
                (object)V.HostFunction(1,(r,a) => runScript(V.ToStringValue(a[0]))),
                (object)V.HostFunction(3,(r,a) => DecodeImage((Record)a[0],a[1],a[2])),
                (object)V.RequireModule("grea/creator-asset-loading",null),
                (object)V.HostFunction(4,(r,a) => OpenAsset((string)a[0],(string)a[1],V.Truth(a[2]),baseline,resolveType,a.Length>3 ? a[3] : null)),
                (object)V.HostFunction(3,(r,a) => OpenRemoteImage((string)a[0],(string)a[1],a[2],resolveType)),
                (object)V.HostFunction(1,(r,a) => {
                    completionQueue.Enqueue((Time.frameCount, a[0]));
                    return V.Undefined;
                }),
                baseline=="38" ? (object)V.HostFunction(2,(r,a) => OpenRemoteBuffer(V.ToStringValue(a[0]),V.ToStringValue(a[1]),resolveType)) : V.Undefined,
                // The source asset cache's holds on loaded assets, counted by the framework's AssetLeases.
                new Record {
                    {"hold", V.HostFunction(1,(r,a) => { HoldView(a.Length>0 ? a[0] : null); return V.Undefined; })},
                    {"letGo", V.HostFunction(1,(r,a) => { LetGoView(a.Length>0 ? a[0] : null); return V.Undefined; })}
                });
        }
    }
}
