using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using Typed = @@NAMESPACE@@.@@ADAPTER@@TypedArray;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    [AddComponentMenu("")]
    public sealed class CreatorCustomGraphic : MaskableGraphic
    {
        static object service;
        static readonly List<CreatorCustomGraphic> sources=new List<CreatorCustomGraphic>();
        static readonly HashSet<string> failures=new HashSet<string>();
        Record component;
        readonly List<UIVertex> vertices=new List<UIVertex>();
        readonly List<int> indices=new List<int>();
        readonly List<CreatorCustomGraphic> extra=new List<CreatorCustomGraphic>();
        int draws;
        Material instance;
        Texture surface;

        internal static void Open(bool modern)
        {
            sources.Clear();failures.Clear();service=null;
            void Declare(string key) => V.DeclareHostPath("cc."+key);
            if(!modern) {
                foreach(string key in new[]{"Assembler","Assembler2D","RenderData","RenderFlow","Material","MaterialVariant","renderer","gfx"})Declare(key);
                object cc=V.GlobalValue("cc");
                foreach(string key in new[]{"gfx","renderer"})
                    if(V.IsUnboundHostMember(cc,key) || V.IsNullish((object)V.Index(cc,key)))
                        V.BindHostPath("cc."+key,new Record());
                V.BindDeclaredConstructor("cc.Material",(r,a)=>V.InvokeMember(service,"initMaterial",new[]{r}));
                V.BindDeclaredConstructor("cc.MaterialVariant",(r,a)=>V.InvokeMember(service,"initVariant",new[]{r,a.Length>0?a[0]:null}));
                V.BindDeclaredConstructor("cc.Assembler",(r,a)=>{
                    var extend=(object)V.Index(r,"_extendNative");if(V.IsCallable(extend))V.CallFunction(extend,r);return V.Undefined;
                });
                V.BindDeclaredConstructor("cc.Assembler2D",(r,a)=>V.InvokeMember(service,"initAssembler",new[]{r}));
            }
            object setup=V.RequireModule("grea/creator"+(modern?"38":"24")+"/renderer",null);
            service=V.CallFunction(setup,V.Undefined,(object)V.GlobalValue("cc"),(object)V.HostFunction(8,(r,a)=>{
                var entry=SourceSceneLifecycle.Lookup(a[0]);
                if(entry?.Spec.native is CreatorCustomGraphic graphic && graphic)graphic.Submit(a);
                return V.Undefined;
            }));
        }

        internal static object InitBase(object r)
        {
            if(service!=null)V.InvokeMember(service,"initBase",new[]{r});
            return V.Undefined;
        }
        internal void Attach(Record value){component=value;raycastTarget=false;if(!sources.Contains(this))sources.Add(this);}
        internal static void DrawFrame()
        {
            if(service==null)return;
            try{V.InvokeMember(service,"validate",Array.Empty<object>());}catch(Exception ex){Report(null,ex);}
            foreach(var graphic in sources.ToArray()) {
                if(!graphic || !graphic.isActiveAndEnabled || graphic.component==null)continue;
                graphic.draws=0;
                try{V.InvokeMember(service,"draw",new object[]{graphic.component});}catch(Exception ex){Report(graphic,ex);}
                if(graphic.draws==0 && graphic.indices.Count!=0){graphic.indices.Clear();graphic.SetVerticesDirty();}
                for(int i=Math.Max(0,graphic.draws-1);i<graphic.extra.Count;i++)graphic.extra[i].enabled=false;
            }
        }
        static void Report(CreatorCustomGraphic g,Exception ex)
        {
            string message=(g ? g.name+" " : "")+ex.GetBaseException().Message;
            if(failures.Add(message))Debug.LogError("GREA custom renderer "+message);
        }
        protected override void OnDestroy(){sources.Remove(this);if(instance)Destroy(instance);base.OnDestroy();}
        public override Texture mainTexture=>surface ? surface : Texture2D.whiteTexture;
        protected override void OnPopulateMesh(VertexHelper vh){vh.Clear();if(indices.Count>0)vh.AddUIVertexStream(vertices,indices);}

        static object Get(object v,object key)=>(object)V.Index(v,key);
        static int Number(object v,string key)=>(int)V.ToNumber(Get(v,key));
        void Submit(object[] a)
        {
            var target=this;
            if(draws>0) {
                if(extra.Count<draws) {
                    var go=new GameObject("Source draw",typeof(RectTransform));go.layer=gameObject.layer;
                    go.transform.SetParent(transform,false);
                    var rect=(RectTransform)go.transform;rect.anchorMin=Vector2.zero;rect.anchorMax=Vector2.one;rect.sizeDelta=Vector2.zero;rect.pivot=rectTransform.pivot;
                    var leaf=go.AddComponent<CreatorCustomGraphic>();leaf.raycastTarget=false;extra.Add(leaf);
                }
                target=extra[draws-1];target.enabled=true;
            }
            target.ReadDraw(a,component);draws++;
        }

        void ReadDraw(object[] a,Record source)
        {
            object fmt=a[3], elements=Get(fmt,"_elements");
            var raw=SourceEngineNodes.VertexBytes(a[4]);var ix=a[5] as Typed;
            int stride=Number(fmt,"_bytes"),start=(int)V.ToNumber(a[6]),count=(int)V.ToNumber(a[7]);
            if(count<0 || count%3!=0 || stride<=0)throw new InvalidOperationException("Invalid triangle draw");
            var attributes=new List<(string name,int offset,int type,int size)>();
            for(int i=0;i<Number(elements,"length");i++){
                var e=Get(elements,i);attributes.Add((V.ToStringValue(Get(e,"name")),Number(e,"offset"),Number(e,"type"),Number(e,"num")));
            }
            vertices.Clear();indices.Clear();
            int Index(int i) => ix==null ? start+i : Convert.ToInt32(ix[start+i]);
            // Model-space assemblers expect the renderer to perform the node transform.
            // World-space assemblers have already applied it to the submitted vertices.
            object node=Get(source,"node");
            Matrix4x4 world=Matrix4x4.identity;
            if(!CreatorComponentTypes.Is38) {
                var m=Get(Get(node,"_worldMatrix"),"m");
                for(int i=0;i<16;i++)world[i]=(float)V.ToNumber(Get(m,i));
            }
            object defines=V.IsNullish(a[1]) ? null : Get(a[1],"_defines");
            bool usesModel=!CreatorComponentTypes.Is38 && !V.IsNullish(defines) && V.Truth(Get(defines,"CC_USE_MODEL"));
            var inverse=usesModel?Matrix4x4.identity:world.inverse;var remap=new Dictionary<int,int>();
            for(int i=0;i<count;i++){
                int index=Index(i);
                if(!remap.TryGetValue(index,out int local)){
                    if(index<0 || (long)(index+1)*stride>raw.Count)throw new InvalidOperationException("Vertex buffer index out of bounds");
                    var v=UIVertex.simpleVert;
                    foreach(var attr in attributes){
                        int at=raw.Offset+index*stride+attr.offset;
                        float F(int k)=>BitConverter.ToSingle(raw.Array,at+k*4);
                        if(attr.name=="a_position" && attr.type==5126)v.position=inverse.MultiplyPoint3x4(new Vector3(F(0),F(1),attr.size>2?F(2):0));
                        else if((attr.name=="a_uv0" || attr.name=="a_texCoord") && attr.type==5126)v.uv0=new Vector2(F(0),F(1));
                        else if(attr.name=="a_color" && attr.type==5121)v.color=new Color32(raw.Array[at],raw.Array[at+1],raw.Array[at+2],raw.Array[at+3]);
                        else if(attr.name=="a_color" && attr.type==5126)v.color=new Color(F(0),F(1),F(2),F(3));
                        else if(attributes.Count==1 && attr.type==5126 && attr.size==1){
                            v.uv0=new Vector2(F(0),0);
                            var bounds=rectTransform.rect;v.position=new Vector2((index&1)==0?bounds.xMin:bounds.xMax,(index&2)==0?bounds.yMin:bounds.yMax);
                        } else throw new NotSupportedException("Unsupported vertex attribute "+attr.name);
                    }
                    local=vertices.Count;remap[index]=local;vertices.Add(v);
                }
                indices.Add(local);
            }
            ApplyMaterial(a[1],a[2],world);
            SetVerticesDirty();
        }

        void ApplyMaterial(object mat,object uniforms,Matrix4x4 world)
        {
            if(V.IsNullish(mat))return;
            var template=CreatorSpriteMaterial.Template(mat,out var shader);
            if(shader){
                if(!instance || instance.shader!=shader){if(instance)Destroy(instance);instance=template?new Material(template):new Material(shader);material=instance;}
                CreatorSpriteMaterial.UseHostTextureCoordinates(instance);
                instance.SetMatrix("_GreaSourceToWorld",rectTransform.localToWorldMatrix*world.inverse);
                if(uniforms is Record record)foreach(var k in record.Keys) {
                    string name=CreatorAssetPackages.ShaderProperty(instance,(string)k);
                    object value=Get(Get(uniforms,(string)k),"value");
                    if(CreatorAssetPackages.ShaderTexture(value) is Texture tex)instance.SetTexture(name,tex);
                    else if(value is Typed t && t.Count>=4) {
                        var vectors=new Vector4[t.Count/4];var bytes=SourceEngineNodes.VertexBytes(t);
                        for(int j=0;j<vectors.Length;j++){int o=bytes.Offset+16*j;vectors[j]=new Vector4(BitConverter.ToSingle(bytes.Array,o),BitConverter.ToSingle(bytes.Array,o+4),BitConverter.ToSingle(bytes.Array,o+8),BitConverter.ToSingle(bytes.Array,o+12));}
                        if(vectors.Length==1)instance.SetVector(name,vectors[0]);else instance.SetVectorArray(name,vectors);
                    } else if (value is IConvertible && instance.HasProperty(name)) instance.SetFloat(name,(float)V.ToNumber(value));
                }
            } else {
                if(instance){Destroy(instance);instance=null;material=null;}
                object properties=Get(mat,"_props");
                surface=V.IsNullish(properties)?null:CreatorAssetPackages.ShaderTexture(Get(properties,"texture"));
            }
            SetMaterialDirty();
        }
    }
}
