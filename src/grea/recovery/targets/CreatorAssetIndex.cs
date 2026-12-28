using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using Object = UnityEngine.Object;

namespace Grea
{
    [Serializable] public sealed class CreatorLoadEntry
    {
        public string bundle, uuid, kind, name, logicalPath, storage, resource, path, graph, textureId, imageId, shader;
        // A material: its effect UUID, technique, source defines (JSON) and which authored properties are colours.
        public string effect, definesJson;
        public int technique;
        public string[] deps, techniqueShaders, eulerPaths, colorProps;
        public int[] sampler;
        public float[] border, offset, original, size;
        public float clipSpeed;
        public bool clipSpeedKnown;
    }

    public static class CreatorAssetIndex
    {
        public const string Root = CreatorContent.PackageConfig;
        public const string IndexFile = "AssetIndex.json";
        [Serializable] public sealed class Redirect { public string source,target; }
        [Serializable] public sealed class Document
        {
            public CreatorLoadEntry[] entries;
            public Redirect[] redirects;
            Dictionary<(string bundle, string kind, string address), CreatorLoadEntry> addresses, aliases;

            static void Add(Dictionary<(string, string, string), CreatorLoadEntry> index,
                            (string, string, string) key, CreatorLoadEntry entry)
            {
                if (!index.TryGetValue(key, out var previous)) index.Add(key, entry);
                else if (previous != entry) index[key] = null;
            }

            public CreatorLoadEntry FindAddress(string bundle, string kind, string address)
            {
                if (String.IsNullOrEmpty(bundle) || String.IsNullOrEmpty(kind) || String.IsNullOrEmpty(address)) return null;
                if (addresses == null)
                {
                    addresses = new Dictionary<(string, string, string), CreatorLoadEntry>();
                    aliases = new Dictionary<(string, string, string), CreatorLoadEntry>();
                    foreach (var entry in entries ?? Array.Empty<CreatorLoadEntry>())
                    {
                        if (String.IsNullOrEmpty(entry.logicalPath) || String.IsNullOrEmpty(entry.path)) continue;
                        Add(addresses, (entry.bundle, entry.kind, entry.logicalPath), entry);
                        if (entry.kind != "cc.SpriteFrame" || String.IsNullOrEmpty(entry.name) || entry.name.IndexOf('/') >= 0)
                            continue;
                        int slash = entry.logicalPath.LastIndexOf('/');
                        string alias = entry.logicalPath.Substring(0, slash + 1) + entry.name;
                        Add(aliases, (entry.bundle, entry.kind, alias), entry);
                    }
                }
                var key = (bundle, kind, address);
                return addresses.TryGetValue(key, out var exact) ? exact :
                    aliases.TryGetValue(key, out var aliasEntry) ? aliasEntry : null;
            }
        }
        static Document document;
        static Dictionary<string,CreatorLoadEntry> uniqueUuid;
        static Dictionary<string,CreatorLoadEntry> entries;
        static readonly Dictionary<string,WeakReference<Texture2D>> images = new Dictionary<string,WeakReference<Texture2D>>();
        static readonly Dictionary<string,WeakReference<Sprite>> sprites = new Dictionary<string,WeakReference<Sprite>>();

        public static CreatorLoadEntry Find(string bundle, string uuid)
        {
            if (entries == null) {
                var source = CreatorContent.Load<TextAsset>(Root+IndexFile);
                if (!source) throw new InvalidDataException("Missing Creator asset index");
                entries = new Dictionary<string,CreatorLoadEntry>();
                var doc=document=JsonUtility.FromJson<Document>(source.text);
                uniqueUuid=new Dictionary<string,CreatorLoadEntry>();
                foreach (var entry in doc.entries) {
                    entries.Add(entry.bundle+":"+entry.uuid,entry);
                    uniqueUuid[entry.uuid]=uniqueUuid.ContainsKey(entry.uuid)?null:entry;
                }
                var redirects=new Dictionary<string,string>();
                foreach(var edge in doc.redirects??Array.Empty<Redirect>()) redirects[edge.source]=edge.target;
                foreach(var edge in redirects) {
                    string key=edge.Value;
                    var seen=new HashSet<string>{edge.Key};
                    while (redirects.TryGetValue(key, out var next)) {
                        if (!seen.Add(key)) { key = null; break; }
                        key = next;
                    }
                    CreatorLoadEntry resolved = null;
                    if (key != null) entries.TryGetValue(key, out resolved);
                    entries[edge.Key] = resolved;
                }
            }
            entries.TryGetValue(bundle+":"+uuid, out var result);
            return result;
        }

        // Rewritten callers use the Creator bundle address, even when Unity renames its directory or file.
        public static CreatorLoadEntry FindAddress(string bundle, string kind, string address)
        {
            if (document == null) Find(bundle, "");
            return document.FindAddress(bundle, kind, address);
        }

        public static Sprite LoadSprite(string bundle, string address)
        {
            var entry = FindAddress(bundle, "cc.SpriteFrame", address);
            return entry == null ? null : Image(entry) as Sprite;
        }

        // The sprite's area in pixels of its source picture. Unity scales a picture above its Max Size down and lowers the
        // pixels per unit with it; the importer writes 100 for the picture at full size.
        public static Rect SourceRect(Sprite sprite)
        {
            var area=sprite.rect;
            float scale=sprite.pixelsPerUnit>0 ? 100f/sprite.pixelsPerUnit : 1f;
            return Mathf.Approximately(scale,1f) ? area : new Rect(area.position*scale,area.size*scale);
        }

        public static CreatorLoadEntry Serialized(string bundle,string uuid)
        {
            var entry=Find(bundle,uuid);
            if (entry != null || entries.ContainsKey(bundle+":"+uuid)) return entry;
            return uniqueUuid.TryGetValue(uuid,out var unique)?unique:null;
        }

        public static TextAsset Payload(CreatorLoadEntry entry)
        {
            // Data assets (config, text, binary, effect, material and atlas tables) live at their own content path.
            var file = CreatorContent.Load<TextAsset>(entry.path);
            if (!file) throw new InvalidDataException("Missing Creator data "+entry.uuid+" at "+entry.path);
            return file;
        }

        // A prefab or scene loads only as the native asset the full import made; the source graph is a conversion
        // input outside Assets and is never loaded at runtime.
        public static Object Imported(CreatorLoadEntry entry)
        {
            if (String.IsNullOrEmpty(entry.path)) return null;
#if UNITY_EDITOR
            if (!File.Exists(entry.path)) return null;
            var asset = UnityEditor.AssetDatabase.LoadMainAssetAtPath(entry.path);
            return asset && !(asset is UnityEditor.SceneAsset) ? asset : null;
#else
            return CreatorContent.Exists(entry.path) ? CreatorContent.Load<Object>(entry.path) : null;
#endif
        }

        // Images are the textures and Sprites the full import made: a frame is its image's Sprite (the import sets
        // its border), a texture the image's Texture2D. Both load from the content like any other asset.
        public static Object Image(CreatorLoadEntry e)
        {
            string key=e.bundle+":"+e.uuid;
            if (e.storage=="sprite" && sprites.TryGetValue(key,out var frame) && frame.TryGetTarget(out var cached) && cached) return cached;
            // Creator textures with distinct sampler states must not change a shared image's sampling state.
            string imageKey=e.kind=="cc.Texture2D" && e.sampler!=null ? key : e.path;
            if (!images.TryGetValue(imageKey,out var image) || !image.TryGetTarget(out var texture) || !texture) {
                var imported = CreatorContent.Load<Texture2D>(e.path);
                if (!imported) throw new InvalidDataException("Missing imported image "+e.path);
                texture = imageKey==e.path ? imported : Copy(imported);
                if (texture.wrapMode!=TextureWrapMode.Clamp) texture.wrapMode = TextureWrapMode.Clamp;
                images[imageKey]=new WeakReference<Texture2D>(texture);
            }
            if (e.storage!="sprite") return texture;
            var sprite=CreatorContent.Load<Sprite>(e.path);
            if (!sprite || sprite.texture!=texture) {
                // An image the import left as a plain texture: the frame is the whole image with its source border.
                var b=e.border;
                var border=b!=null && b.Length==4 ? new Vector4(b[0],b[1],b[2],b[3]) : Vector4.zero;
                sprite=Sprite.Create(texture,new Rect(0,0,texture.width,texture.height),new Vector2(.5f,.5f),
                                     100f,0,SpriteMeshType.FullRect,border);
                sprite.name=e.name;
            }
            sprites[key]=new WeakReference<Sprite>(sprite);return sprite;
        }

        // A separate texture with the same pixels, copied on the GPU (imported images are not CPU-readable).
        static Texture2D Copy(Texture2D source)
        {
            var copy=new Texture2D(source.width,source.height,source.format,source.mipmapCount>1,!source.isDataSRGB) {name=source.name};
            Graphics.CopyTexture(source,copy);
            return copy;
        }
    }
}
