using System;
using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class CreatorAssetPackages
    {
        static Record RenderClass(string name, string parent, Func<object,object[],object> construct)
        {
            var ctor = (object)V.BindDeclaredConstructor(name, construct);
            V.DeclareHostPath(parent);
            var baseType = (object)V.Index((object)V.GlobalValue("cc"), parent.Substring(3));
            var prototype = (Record)V.Index(ctor,"prototype");
            var objects = (object)V.GlobalValue("Object");
            V.InvokeMember(objects,"setPrototypeOf",new object[]{prototype,(object)V.Index(baseType,"prototype")});
            V.InvokeMember(objects,"setPrototypeOf",new[]{ctor,baseType});
            return prototype;
        }

        static object AllocateTarget(Record view, int width, int height, int depth)
        {
            if (width <= 0 || height <= 0 || width > SystemInfo.maxTextureSize || height > SystemInfo.maxTextureSize)
                throw V.ThrowError("RangeError", "Invalid render texture dimensions " + width + "x" + height);
            var handle = loaded.GetValue(view, _ => new Handle());
            var old = handle.Asset as RenderTexture;
            if (!old || old.width != width || old.height != height || old.depth != depth) {
                var target = new RenderTexture(width,height,depth,RenderTextureFormat.ARGB32) {
                    name = V.ToStringValue((object)V.Index(view,"name")),
                    filterMode = FilterMode.Bilinear, wrapMode = TextureWrapMode.Clamp
                };
                if (!target.Create()) { UnityEngine.Object.Destroy(target); throw V.ThrowError("Error","RenderTexture allocation failed"); }
                handle.Asset = target;
                handle.OwnedTexture = true;
                if (old) { old.Release(); UnityEngine.Object.Destroy(old); }
            }
            V.WriteProperty(view,"width",width);
            V.WriteProperty(view,"height",height);
            V.WriteProperty(view,"loaded",true);
            return V.Undefined;
        }

        static object ReadTarget(Record view, object buffer, int x, int y, int width, int height, bool modern)
        {
            if (!(Native(view) is RenderTexture target)) return modern ? null : buffer;
            if (width == 0) width = target.width;
            if (height == 0) height = target.height;
            if (x < 0 || y < 0 || width <= 0 || height <= 0 || width > target.width-x || height > target.height-y)
                throw V.ThrowError("RangeError","Invalid RenderTexture readback rectangle");
            int size = checked(width*height*4);
            if (V.IsNullish(buffer))
                buffer = V.Construct((object)V.GlobalValue("Uint8Array"),new object[]{size});
            var destination = SourceEngineNodes.VertexBytes(buffer);
            if (destination.Count < size) {
                if (modern) return null;
                throw V.ThrowError("RangeError","RenderTexture destination too small");
            }
            var previous = RenderTexture.active;
            var pixels = new Texture2D(width,height,TextureFormat.RGBA32,false,true);
            try {
                RenderTexture.active = target;
                pixels.ReadPixels(new Rect(x,y,width,height),0,0,false);
                var bytes = pixels.GetRawTextureData();
                Buffer.BlockCopy(bytes,0,destination.Array,destination.Offset,size);
            } finally {
                RenderTexture.active = previous;
                UnityEngine.Object.Destroy(pixels);
            }
            return buffer;
        }

        static int OptionalInt(object[] args, int index)
            => index >= args.Length || V.IsNullish(args[index]) ? 0 : TextureInt(args[index]);
    }
}
