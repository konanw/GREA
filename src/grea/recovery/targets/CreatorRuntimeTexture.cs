using System;
using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class CreatorAssetPackages
    {
        static int nextTextureId;

        internal static Record InstallTexture(bool modern)
        {
            if (modern) RenderClass("cc.TextureBase", "cc.Asset", (receiver,args) => {
                InitTexture((Record)receiver, true);
                return V.Undefined;
            });
            return RenderClass("cc.Texture2D", modern ? "cc.TextureBase" : "cc.Asset", (receiver,args) => {
                InitTexture((Record)receiver, modern);
                return V.Undefined;
            });
        }

        static void InitTexture(Record view, bool modern)
        {
            if (!modern) @@NAMESPACE@@.@@PROFILE@@.BindNodeEvents(view);
            view.DefineHidden("_id", "Tex." + (++nextTextureId).ToString(System.Globalization.CultureInfo.InvariantCulture));
            view.DefineHidden("_minFilter", modern ? 2 : 9729);
            view.DefineHidden("_magFilter", modern ? 2 : 9729);
            view.DefineHidden("_wrapS", modern ? 0 : 33071);
            view.DefineHidden("_wrapT", modern ? 0 : 33071);
            view.DefineHidden("_format", modern ? 35 : 16);
            view.DefineHidden("_hashDirty", true);
            view.DefineHidden("_packable", true);
            view.DefineHidden("loaded", modern);
            view.DefineHidden("isValid", true);
            view.DefineHidden("width", modern ? 1 : 0);
            view.DefineHidden("height", modern ? 1 : 0);
        }

        static Record Implementation24(Record view)
        {
            var handle=loaded.GetValue(view,_=>new Handle());
            if (handle.Implementation==null) {
                handle.Implementation=new Record();
                loaded.Add(handle.Implementation,handle);
            }
            return handle.Implementation;
        }

        internal static void TextureMethod(Record proto, string name, int arity, Func<Record,object[],object> fn)
            => proto.DefineHidden(name,V.HostFunction(arity,(r,a)=>fn((Record)r,a)));

        internal static object TextureArg(object[] args, int index) => index < args.Length ? args[index] : (object)V.Undefined;
        internal static int TextureInt(object value) => (int)V.ToNumber(value);
        internal static int TextureField(Record r,string key) => TextureInt((object)V.Index(r,key));

        internal static void TextureEnums(bool modern)
        {
            V.BindHostPath("cc.Texture2D.PixelFormat", new Record {
                {"RGBA8888",modern ? 35 : 16}, {"RGB888",modern ? 24 : 15},
                {"A8",modern ? 1 : 9}, {"RGBA32F",modern ? 44 : 20}
            });
            var filter=new Record {{"NEAREST",modern ? 1 : 9728},{"LINEAR",modern ? 2 : 9729}};
            var wrap=new Record {{"REPEAT",modern ? 0 : 10497},{"MIRRORED_REPEAT",modern ? 1 : 33648},{"CLAMP_TO_EDGE",modern ? 2 : 33071}};
            if(modern){filter.Add("NONE",0); wrap.Add("CLAMP_TO_BORDER",3);}
            V.BindHostPath("cc.Texture2D.Filter",filter);
            V.BindHostPath("cc.Texture2D.WrapMode",wrap);
        }

        static TextureFormat TextureFormatFor(int format, bool modern, out int stride)
        {
            if(format == (modern ? 35 : 16)){stride=4;return TextureFormat.RGBA32;}
            if(format == (modern ? 24 : 15)){stride=3;return TextureFormat.RGB24;}
            if(format == (modern ? 1 : 9)){stride=1;return TextureFormat.Alpha8;}
            if(format == (modern ? 44 : 20)){stride=16;return TextureFormat.RGBAFloat;}
            throw V.ThrowError("RangeError","Unsupported raw Texture2D pixel format " + format);
        }

        static TextureWrapMode TextureWrap(int value) => value==0 || value==10497 ? TextureWrapMode.Repeat :
            value==1 || value==33648 ? TextureWrapMode.Mirror : TextureWrapMode.Clamp;

        internal static void ApplySampler(Record r)
        {
            if (!(Native(r) is Texture2D t)) return;
            if (loaded.TryGetValue(r, out var handle) && handle.DecodedImage)
                handle.FlipImage = V.Truth((object)V.Index(r,"_flipY"));
            t.filterMode = TextureField(r,"_magFilter") is 1 or 9728 ? FilterMode.Point : FilterMode.Bilinear;
            t.wrapModeU = TextureWrap(TextureField(r,"_wrapS"));
            t.wrapModeV = TextureWrap(TextureField(r,"_wrapT"));
        }

        internal static void SetSampler(Record r,string a,string b,object[] values)
        {
            V.WriteProperty(r,a,TextureArg(values,0));
            V.WriteProperty(r,b,TextureArg(values,1));
            V.WriteProperty(r,"_hashDirty",true);
            ApplySampler(r);
        }

        internal static Texture2D StoreTexture(Record r, bool modern, int w, int h, int format,
                                               int levels, object pixels, int level=0, bool reset=false)
        {
            var unityFormat = TextureFormatFor(format, modern, out int stride);
            if(w<1 || h<1 || w>SystemInfo.maxTextureSize || h>SystemInfo.maxTextureSize)
                throw V.ThrowError("RangeError","Invalid Texture2D size " + w + "x" + h);
            int maximumLevels = 1 + (int)Math.Floor(Math.Log(Math.Max(w,h),2));
            if(levels<1 || levels>maximumLevels || level<0 || level>=levels)
                throw V.ThrowError("RangeError","Invalid Texture2D mip level");
            byte[] bytes = null;
            if (!V.IsNullish(pixels)) {
                bytes = CreatorNetworkEvents.CopyBufferSource(pixels);
                int needed = checked(Math.Max(1,w>>level)*Math.Max(1,h>>level)*stride);
                if(bytes==null || bytes.Length<needed)
                    throw V.ThrowError("RangeError","Texture2D mip " + level + " needs " + needed + " bytes, received " + (bytes?.Length ?? 0));
            }
            var handle = loaded.GetValue(r, _=>new Handle());
            var previous = handle.Asset as Texture2D;
            bool create = reset || !handle.OwnedTexture || !previous || previous.width!=w || previous.height!=h ||
                          previous.format!=unityFormat || previous.mipmapCount!=levels;
            var texture = create ? new Texture2D(w,h,unityFormat,levels,true) : previous;
            try {
                if(bytes!=null) {
                    texture.SetPixelData(bytes,level);
                    texture.Apply(!modern && levels>1,false);
                }
            } catch {
                if(create) UnityEngine.Object.Destroy(texture);
                throw;
            }
            if(create && handle.OwnedTexture && previous) UnityEngine.Object.Destroy(previous);
            handle.ClearSampler();
            handle.DecodedImage=false;
            handle.Asset=texture;
            handle.OwnedTexture=true;
            V.WriteProperty(r,"width",w);
            V.WriteProperty(r,"height",h);
            V.WriteProperty(r,"_format",format);
            V.WriteProperty(r,"_hashDirty",true);
            ApplySampler(r);
            return texture;
        }

        internal static object DisposeTexture(Record r,bool modern)
        {
            if(V.StrictEqual((object)V.Index(r,"isValid"),false)) return modern ? (object)false : V.Undefined;
            if(loaded.TryGetValue(r,out var handle)) {
                handle.ClearSampler();
                if(handle.OwnedTexture && handle.Asset) {
                    if (handle.Asset is RenderTexture target) target.Release();
                    UnityEngine.Object.Destroy(handle.Asset);
                }
                handle.Asset=null;
                handle.OwnedTexture=false;
            }
            V.WriteProperty(r,"isValid",false);
            return modern ? (object)true : V.Undefined;
        }
    }
}
