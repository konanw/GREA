using System;
using System.Runtime.CompilerServices;
using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static partial class CreatorAssetPackages
    {
        public sealed class RuntimeFrame
        {
            internal object Source;
            internal Record Rectangle, OriginalSize, Offset;
            internal bool Rotated, FlipX, FlipY;
            public int Revision { get; internal set; }
            public Texture Texture => ShaderTexture(Source);
            public Rect Region {
                get {
                    var tex=Texture;
                    return Rectangle==null ? new Rect(0,0,tex?tex.width:0,tex?tex.height:0) :
                        new Rect(Field(Rectangle,"x"),Field(Rectangle,"y"),Field(Rectangle,"width"),Field(Rectangle,"height"));
                }
            }
            static float Field(Record r,string name) => (float)V.ToNumber((object)V.Index(r,name));
            public Vector2 UV(float x,float y)
            {
                if (FlipX) x=1-x;
                if (FlipY) y=1-y;
                var rect=Region; var t=Texture;
                return Rotated ? new Vector2((rect.x+y*rect.height)/t.width,(rect.y+x*rect.width)/t.height) :
                    new Vector2((rect.x+x*rect.width)/t.width,(rect.y+(1-y)*rect.height)/t.height);
            }
        }
        static readonly ConditionalWeakTable<Record,RuntimeFrame> frames = new ConditionalWeakTable<Record,RuntimeFrame>();
        public static RuntimeFrame Frame(object value) => value is Record r && frames.TryGetValue(r,out var f) ? f : null;

        static void OpenFrames(bool modern)
        {
            object Assign(Record r,object[] a) {
                var f=frames.GetValue(r,_=>new RuntimeFrame());
                object texture=TextureArg(a,0);
                if (a.Length==1 && V.StrictEqual(texture,f.Source)) return V.Undefined;
                if (texture is string || (modern && V.IsNullish(texture))) return V.Undefined;
                f.Source=texture;
                f.Rectangle=TextureArg(a,1) as Record;
                f.Rotated=V.Truth(TextureArg(a,2));
                f.Offset=TextureArg(a,3) as Record;
                f.OriginalSize=TextureArg(a,4) as Record;
                f.Revision++;
                return true;
            }
            var proto=RenderClass("cc.SpriteFrame","cc.Asset",(r,a)=>{
                var f=frames.GetValue((Record)r,_=>new RuntimeFrame());
                if (!modern && a.Length>0) Assign((Record)r,a);
                return V.Undefined;
            });
            RuntimeFrame Current(object view) => frames.GetValue((Record)view,_=>new RuntimeFrame());
            Record RectValue(object r) {
                var box=Current(r).Region;
                return new Record{{"x",box.x},{"y",box.y},{"width",box.width},{"height",box.height}};
            }
            if (modern) {
                SourceEngineNodes.Property(proto,"texture",r=>Current(r).Source,(r,v)=>Assign((Record)r,new[]{v}));
                SourceEngineNodes.Property(proto,"rect",RectValue,(r,v)=>{var f=Current(r);f.Rectangle=v as Record;f.Revision++;});
                SourceEngineNodes.Property(proto,"flipUVX",r=>Current(r).FlipX,(r,v)=>{var f=Current(r);f.FlipX=V.Truth(v);f.Revision++;});
                SourceEngineNodes.Property(proto,"flipUVY",r=>Current(r).FlipY,(r,v)=>{var f=Current(r);f.FlipY=V.Truth(v);f.Revision++;});
            } else {
                TextureMethod(proto,"setTexture",5,Assign);
                TextureMethod(proto,"getTexture",0,(r,a)=>Frame(r)?.Source);
                TextureMethod(proto,"getRect",0,(r,a)=>RectValue(r));
                TextureMethod(proto,"getOriginalSize",0,(r,a)=>{
                    var frame=Current(r);
                    var size=frame.OriginalSize;
                    var texture=frame.Texture;
                    return size!=null ? new Record{{"width",(object)V.Index(size,"width")},{"height",(object)V.Index(size,"height")}} :
                        new Record{{"width",texture ? texture.width : 0},{"height",texture ? texture.height : 0}};
                });
                TextureMethod(proto,"setFlipX",1,(r,a)=>{var f=Current(r);f.FlipX=V.Truth(TextureArg(a,0));f.Revision++;return V.Undefined;});
                TextureMethod(proto,"setFlipY",1,(r,a)=>{var f=Current(r);f.FlipY=V.Truth(TextureArg(a,0));f.Revision++;return V.Undefined;});
            }
        }
    }
}
