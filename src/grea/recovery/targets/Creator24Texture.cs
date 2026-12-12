using System;
using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class CreatorAssetPackages
    {
        public static void OpenTexture24()
        {
            Record proto=InstallTexture(false);
            TextureEnums(false);
            OpenRenderTarget24();
            OpenFrames(false);
            TextureMethod(proto,"initWithData",4,(r,a)=>{
                Put24(r,TextureArg(a,0),TextureInt(TextureArg(a,1)),TextureInt(TextureArg(a,2)),TextureInt(TextureArg(a,3)));
                V.WriteProperty(r,"loaded",true);
                object emit=V.Index(r,"emit");
                if (V.IsCallable(emit)) V.CallFunction(emit,r,"load");
                return true;
            });
            TextureMethod(proto,"getImpl",0,(r,a)=>Implementation24(r));
            TextureMethod(proto,"getPixelFormat",0,(r,a)=>V.Index(r,"_format"));
            TextureMethod(proto,"setFilters",2,(r,a)=>{SetSampler(r,"_minFilter","_magFilter",a);return V.Undefined;});
            TextureMethod(proto,"setWrapMode",2,(r,a)=>{SetSampler(r,"_wrapS","_wrapT",a);return V.Undefined;});
            TextureMethod(proto,"update",1,UpdateTexture24);
            TextureMethod(proto,"destroy",0,(r,a)=>DisposeTexture(r,false));
        }

        static void OpenRenderTarget24()
        {
            var proto = RenderClass("cc.RenderTexture","cc.Texture2D",(receiver,args)=>{
                InitTexture((Record)receiver,false);
                return V.Undefined;
            });
            V.BindHostPath("cc.RenderTexture.DepthStencilFormat",new Record {
                {"RB_FMT_D16",33189},{"RB_FMT_S8",36168},{"RB_FMT_D24S8",34041}
            });
            TextureMethod(proto,"initWithSize",3,(r,a)=>{
                int width=OptionalInt(a,0), height=OptionalInt(a,1), format=OptionalInt(a,2);
                return AllocateTarget(r,width==0?CreatorRenderOutput.Width:width,height==0?CreatorRenderOutput.Height:height,
                    format==0?0:format==33189?16:24);
            });
            TextureMethod(proto,"readPixels",5,(r,a)=>ReadTarget(r,TextureArg(a,0),OptionalInt(a,1),OptionalInt(a,2),
                OptionalInt(a,3),OptionalInt(a,4),false));
        }

        static void Put24(Record r,object pixels,int format,int w,int h)
        {
            int levels=V.Truth((object)V.Index(r,"_genMipmaps")) && w>0 && h>0 ? 1+(int)Math.Floor(Math.Log(Math.Max(w,h),2)) : 1;
            StoreTexture(r,false,w,h,format,levels,pixels);
        }

        static object UpdateTexture24(Record r,object[] args)
        {
            object options=TextureArg(args,0);
            if(V.IsNullish(options))return V.Undefined;
            object Get(string key)=>(object)V.Index(options,key);
            foreach (string key in new[]{"minFilter","magFilter","mipFilter","wrapS","wrapT","genMipmaps","premultiplyAlpha","flipY"}) {
                object value=Get(key);
                if(V.IsUndefined(value))continue;
                V.WriteProperty(r,"_"+key,value);
                if(key.EndsWith("Filter",StringComparison.Ordinal))
                    V.WriteProperty(options,key,TextureInt(value)==9728 ? 0 : 1);
            }
            object width=Get("width"), height=Get("height"), format=Get("format"), pixels=Get("image"), images=Get("images");
            if(!V.IsNullish(images) && TextureInt((object)V.Index(images,"length"))>0) pixels=V.Index(images,0);
            if(!V.IsUndefined(pixels) || !V.IsUndefined(width) || !V.IsUndefined(height) || !V.IsUndefined(format)) {
                int w=V.IsUndefined(width)?TextureField(r,"width"):TextureInt(width);
                int h=V.IsUndefined(height)?TextureField(r,"height"):TextureInt(height);
                int fmt=V.IsUndefined(format)?TextureField(r,"_format"):TextureInt(format);
                if(w>0 && h>0) Put24(r,pixels,fmt,w,h);
                else {V.WriteProperty(r,"width",w);V.WriteProperty(r,"height",h);V.WriteProperty(r,"_format",fmt);}
            }
            V.WriteProperty(r,"_hashDirty",true);
            ApplySampler(r);
            return V.Undefined;
        }
    }
}
