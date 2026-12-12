using UnityEngine;
using UnityEngine.UI;

namespace Grea
{
    [DisallowMultipleComponent]
    public sealed class CreatorMaskShape : BaseMeshEffect
    {
        [SerializeField] int shape;
        [SerializeField] bool inverse;
        [SerializeField] float threshold;
        [SerializeField] Sprite frame;
        [SerializeField] bool usesImageFrame;
        [SerializeField] int segments=64;
        Material alphaMaterial;
        Material previousMaterial;

        public void Configure(int kind,bool inverted,float cutoff,Sprite sprite,int count)
        {
            shape=kind; inverse=inverted; threshold=cutoff; frame=usesImageFrame ? null : sprite; segments=Mathf.Clamp(count,3,10000);
            if (graphic is Image image && shape==2) image.sprite=sprite;
            if (shape==2 && !alphaMaterial) {
                var shader=CreatorContent.Load<Shader>(CreatorContent.Shaders + "Mask/CreatorMaskAlpha.shader");
                if (shader) {
                    previousMaterial=graphic.material;
                    alphaMaterial=new Material(shader){hideFlags=HideFlags.DontSave};
                }
            }
            if (shape==2 && alphaMaterial) {
                alphaMaterial.SetFloat("_AlphaThreshold",threshold);
                alphaMaterial.SetFloat("_InvertTexture",inverse?1:0);
                graphic.material=alphaMaterial;
            } else if (alphaMaterial && graphic.material==alphaMaterial) graphic.material=previousMaterial;
            graphic.SetAllDirty();
        }

        protected override void OnEnable()
        {
            base.OnEnable();
            if (shape==2) Configure(shape,inverse,threshold,usesImageFrame && graphic is Image image ? image.sprite : frame,segments);
        }
        protected override void OnDestroy()
        {
            if (alphaMaterial) {
                if (graphic && graphic.material==alphaMaterial) graphic.material=previousMaterial;
                if (Application.isPlaying) Destroy(alphaMaterial); else DestroyImmediate(alphaMaterial);
            }
            base.OnDestroy();
        }
        public override void ModifyMesh(VertexHelper mesh)
        {
            if (!IsActive() || shape==3) return;
            if (!inverse && shape==2) return;
            var rect=graphic.rectTransform.rect;
            int count=shape==1?segments:4;
            bool keepImage=shape==2 && inverse;
            if (!keepImage) mesh.Clear();
            var clip=rect;
            if (inverse && graphic.canvas) {
                var canvas=(RectTransform)graphic.canvas.rootCanvas.transform;
                var corners=new Vector3[4];canvas.GetWorldCorners(corners);
                foreach (var pt in corners) {
                    var local=(Vector2)graphic.rectTransform.InverseTransformPoint(pt);
                    clip.min=Vector2.Min(clip.min,local);clip.max=Vector2.Max(clip.max,local);
                }
            }
            var center=rect.center;
            int first=mesh.currentVertCount;
            Vector2 uv=keepImage?new Vector2(-1,-1):Vector2.zero;
            if (!inverse) mesh.AddVert(center,graphic.color,uv);
            for (int i=0;i<count;i++) {
                Vector2 direction;
                if (shape==1) {float angle=i*Mathf.PI*2/count;direction=new Vector2(Mathf.Cos(angle),Mathf.Sin(angle));}
                else direction=new Vector2(i==0||i==3?-1:1,i<2?-1:1);
                var p=center+Vector2.Scale(direction,rect.size*.5f);
                mesh.AddVert(p,graphic.color,uv);
                if (inverse) {
                    // Corresponding points on a surrounding rectangle form a ring without cutting its corners.
                    var outline=direction/Mathf.Max(Mathf.Abs(direction.x),Mathf.Abs(direction.y));
                    var outer=center+Vector2.Scale(outline,new Vector2(Mathf.Max(clip.xMax-center.x,center.x-clip.xMin),
                                                                       Mathf.Max(clip.yMax-center.y,center.y-clip.yMin))*1.5f);
                    mesh.AddVert(outer,graphic.color,uv);
                }
            }
            for (int i=0;i<count;i++) {
                int next=(i+1)%count;
                if (!inverse) mesh.AddTriangle(first,first+1+i,first+1+next);
                else {
                    int a=first+2*i,b=first+2*next;
                    mesh.AddTriangle(a,a+1,b);mesh.AddTriangle(b,a+1,b+1);
                }
            }
        }
    }
}
