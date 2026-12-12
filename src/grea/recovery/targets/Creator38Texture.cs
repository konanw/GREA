using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class CreatorAssetPackages
    {
        public static void OpenTexture38()
        {
            Record proto=InstallTexture(true);
            TextureEnums(true);
            OpenRenderTarget38();
            OpenFrames(true);
            TextureMethod(proto,"reset",1,(r,a)=>{
                var info=TextureArg(a,0);
                int Field(string key,int fallback) {
                    object value=V.Index(info,key);
                    return V.IsUndefined(value) ? fallback : TextureInt(value);
                }
                StoreTexture(r,true,Field("width",0),Field("height",0),Field("format",TextureField(r,"_format")),
                             Field("mipmapLevel",1),null,reset:true);
                return V.Undefined;
            });
            TextureMethod(proto,"uploadData",1,(r,a)=>{
                int level=a.Length>1 ? TextureInt(a[1]) : 0;
                if(!(Native(r) is Texture2D tex) || level>=tex.mipmapCount) return V.Undefined;
                if(a.Length>2 && TextureInt(a[2])!=0) throw V.ThrowError("RangeError","Texture2D has one array layer");
                StoreTexture(r,true,tex.width,tex.height,TextureField(r,"_format"),tex.mipmapCount,TextureArg(a,0),level);
                return V.Undefined;
            });
            TextureMethod(proto,"getGFXTexture",0,(r,a)=>Native(r));
            TextureMethod(proto,"getPixelFormat",0,(r,a)=>V.Index(r,"_format"));
            TextureMethod(proto,"setFilters",2,(r,a)=>{SetSampler(r,"_minFilter","_magFilter",a);return V.Undefined;});
            TextureMethod(proto,"setWrapMode",2,(r,a)=>{SetSampler(r,"_wrapS","_wrapT",a);return V.Undefined;});
            TextureMethod(proto,"destroy",0,(r,a)=>DisposeTexture(r,true));
        }

        static void OpenRenderTarget38()
        {
            var proto=RenderClass("cc.RenderTexture","cc.TextureBase",(r,a)=>{
                InitTexture((Record)r,true);
                @@NAMESPACE@@.@@PROFILE@@.BindNodeEvents((Record)r);
                V.WriteProperty(r,"name",a.Length>0?a[0]:"");
                return V.Undefined;
            });
            Record Window(Record r) => loaded.TryGetValue(r,out var handle) && handle.Asset ? handle.Implementation : null;
            object Size(Record r,int width,int height)
            {
                AllocateTarget(r,width,height,24);
                var handle=loaded.GetValue(r,_=>new Handle());
                var window=handle.Implementation ?? (handle.Implementation=new Record());
                V.WriteProperty(window,"width",width);
                V.WriteProperty(window,"height",height);
                return V.Undefined;
            }
            object Reset(Record r,object[] a) {
                var info=TextureArg(a,0);
                if (!V.IsNullish((object)V.Index(info,"passInfo")) || V.Truth((object)V.Index(info,"externalResLow")) ||
                    V.Truth((object)V.Index(info,"externalResHigh")) || V.Truth((object)V.Index(info,"externalFlag")))
                    throw V.ThrowError("TypeError","Custom render passes and external render textures require a graphics adapter");
                V.WriteProperty(r,"name",V.IsNullish((object)V.Index(info,"name"))?"":(object)V.Index(info,"name"));
                return Size(r,TextureInt((object)V.Index(info,"width")),TextureInt((object)V.Index(info,"height")));
            }
            SourceEngineNodes.Property(proto,"window",r=>Window((Record)r));
            TextureMethod(proto,"initialize",1,Reset);
            TextureMethod(proto,"reset",1,Reset);
            TextureMethod(proto,"resize",2,(r,a)=>{
                int width=Mathf.Clamp(OptionalInt(a,0),1,2048), height=Mathf.Clamp(OptionalInt(a,1),1,2048);
                if (Window(r)!=null) Size(r,width,height);
                else {
                    V.WriteProperty(r,"width",width);
                    V.WriteProperty(r,"height",height);
                }
                V.InvokeMember(r,"emit",new object[]{"resize",Window(r)});
                return V.Undefined;
            });
            TextureMethod(proto,"getGFXTexture",0,(r,a)=>Native(r));
            TextureMethod(proto,"readPixels",5,(r,a)=>ReadTarget(r,TextureArg(a,4),OptionalInt(a,0),OptionalInt(a,1),OptionalInt(a,2),OptionalInt(a,3),true));
            TextureMethod(proto,"destroy",0,(r,a)=>DisposeTexture(r,true));
        }
    }
}
