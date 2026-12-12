using UnityEngine;
using UnityEngine.UI;
using System.Runtime.CompilerServices;

namespace Grea
{
    [AddComponentMenu("")]
    public sealed class CreatorFrameImage : RawImage
    {
        CreatorAssetPackages.RuntimeFrame frame;
        int revision;
        Image owner;
        static readonly ConditionalWeakTable<Image,CreatorFrameImage> surfaces = new ConditionalWeakTable<Image,CreatorFrameImage>();
        internal static CreatorFrameImage Of(Image image) => surfaces.TryGetValue(image,out var value) && value ? value : null;

        internal static CreatorFrameImage Bind(Image image, CreatorAssetPackages.RuntimeFrame value)
        {
            var surface = Of(image);
            if (!surface && value != null) {
                var go=new GameObject("Source SpriteFrame", typeof(RectTransform));
                go.layer=image.gameObject.layer;
                var rect=(RectTransform)go.transform;
                rect.SetParent(image.transform,false);
                rect.anchorMin=Vector2.zero;rect.anchorMax=Vector2.one;
                rect.offsetMin=Vector2.zero;rect.offsetMax=Vector2.zero;
                surface=go.AddComponent<CreatorFrameImage>();
                surface.raycastTarget=false;
                surface.owner=image;
                surfaces.Remove(image);
                surfaces.Add(image,surface);
            }
            if (surface) {
                surface.frame=value;
                surface.revision=-1;
                surface.enabled=value!=null;
                surface.Refresh();
            }
            return surface;
        }

        protected override void OnEnable() { base.OnEnable(); Canvas.preWillRenderCanvases+=Refresh; }
        protected override void OnDisable() { Canvas.preWillRenderCanvases-=Refresh; base.OnDisable(); }
        internal void Refresh()
        {
            texture=frame?.Texture;
            if (!owner || frame==null) return;
            material=owner.material;
            color=owner.color;
            if (revision==frame.Revision) return;
            revision=frame.Revision;
            SetVerticesDirty();
        }
        internal bool HasFrame => frame!=null && frame.Texture;
        public override Material GetModifiedMaterial(Material baseMaterial)
        {
            var rendered = base.GetModifiedMaterial(baseMaterial);
            var binding = owner ? owner.GetComponent<CreatorSpriteMaterial>() : null;
            return binding ? binding.SyncRenderingMaterial(baseMaterial, rendered) : rendered;
        }
        protected override void OnPopulateMesh(VertexHelper helper)
        {
            if (!HasFrame) {helper.Clear();return;}
            base.OnPopulateMesh(helper);
            for (int i=0;i<helper.currentVertCount;i++) {
                var vertex=UIVertex.simpleVert;
                helper.PopulateUIVertex(ref vertex,i);
                vertex.uv0=frame.UV(i>=2?1:0,i==1 || i==2?1:0);
                helper.SetUIVertex(vertex,i);
            }
        }
    }
}
