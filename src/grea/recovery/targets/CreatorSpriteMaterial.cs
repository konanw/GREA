using UnityEngine;
using UnityEngine.UI;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    [AddComponentMenu("")]
    public sealed class CreatorSpriteMaterial : MonoBehaviour, IMaterialModifier
    {
        Image face;
        Material effect, previous;
        object source, revision;
        internal static void Bind(Image face, object source)
        {
            var binding=face.GetComponent<CreatorSpriteMaterial>();
            var template=Template(source,out var shader);
            // No material and no shader: a Creator built-in effect, which Unity's default UI material renders.
            if (!shader) {if(binding) binding.Unbind();return;}
            if (!binding) binding=face.gameObject.AddComponent<CreatorSpriteMaterial>();
            if (!binding.face) {binding.face=face;binding.previous=face.material;}
            if (!binding.effect || binding.effect.shader!=shader) {
                if (binding.effect) Destroy(binding.effect);
                binding.effect=template ? new Material(template) : new Material(shader);
            }
            binding.source=source;
            binding.face.material=binding.effect;
            binding.Refresh(true);
        }
        // A loaded source material is a Unity material asset; a material made at runtime from an effect has only its shader.
        internal static Material Template(object source,out Shader shader)
        {
            shader=null;
            if (V.IsNullish(source)) return null;
            string path=(object)V.Index(source,"__sourceMaterial") as string;
            var template=string.IsNullOrEmpty(path) ? null : CreatorContent.Load<Material>(path);
            if (!string.IsNullOrEmpty(path) && !template) throw new System.InvalidOperationException("Missing material "+path);
            if (template) {shader=template.shader;return template;}
            string key=(object)V.Index(source,"__sourceShader") as string;
            if (string.IsNullOrEmpty(key)) return null;
            shader=CreatorContent.Shader(key);
            if (!shader) throw new System.InvalidOperationException("Missing source effect "+key);
            return null;
        }
        void OnEnable() => Canvas.preWillRenderCanvases+=UpdateProperties;
        void OnDisable() => Canvas.preWillRenderCanvases-=UpdateProperties;
        void OnDestroy() => Unbind();
        void UpdateProperties() => Refresh(false);
        void Refresh(bool force)
        {
            if (!effect || V.IsNullish(source)) return;
            object next=V.Index(source,"__propRevision");
            if (!force && V.StrictEqual(next,revision)) return;
            revision=next;
            ApplyProperties(effect,source);
            face.SetMaterialDirty();
            var surface=CreatorFrameImage.Of(face);
            if (surface) {
                surface.Refresh();
                surface.SetMaterialDirty();
            }
        }
        public Material GetModifiedMaterial(Material rendered)
            => SyncRenderingMaterial(face ? face.material : null, rendered);

        internal Material SyncRenderingMaterial(Material baseMaterial, Material rendered)
        {
            // uGUI reuses a stencil copy of the owned effect after source properties change.
            // Update the copy's authored uniforms without replacing its stencil settings.
            if (effect && baseMaterial == effect && rendered && rendered != effect
                && rendered.shader == effect.shader && !V.IsNullish(source))
                ApplyProperties(rendered, source);
            return rendered;
        }
        void Unbind()
        {
            if (face && face.material==effect) face.material=previous;
            if (face && CreatorFrameImage.Of(face) is CreatorFrameImage surface) surface.Refresh();
            if(effect) Destroy(effect);
            effect=null;source=null;
        }
        internal static void ApplyProperties(Material material,object source)
        {
            // The source host already normalizes bound textures for Creator coordinates.
            UseHostTextureCoordinates(material);
            if (!((object)V.Index(source,"_props") is Record props)) return;
            foreach(string key in props.Keys) {
                string name=CreatorAssetPackages.ShaderProperty(material,key);
                if(!material.HasProperty(name))continue;
                object value=V.Index(props,key);
                if(V.IsNullish(value)) continue;
                if(CreatorAssetPackages.ShaderTexture(value) is Texture tex){material.SetTexture(name,tex);continue;}
                if(value is Record record) {
                    object array=V.Index(record,"values");
                    bool packed=!V.IsNullish((object)V.Index(record,"__value_type__")) && !V.IsNullish(array);
                    bool color=!V.IsUndefined((object)V.Index(record,"r"));
                    var vector=Vector4.zero;
                    for(int i=0;i<4;i++){
                        object v=packed?(object)V.Index(array,i):(object)V.Index(record,(color?"rgba":"xyzw")[i].ToString());
                        if(!V.IsNullish(v))vector[i]=(float)V.ToNumber(v)/(color?255f:1f);
                    }
                    material.SetVector(name,vector);
                } else if(value is bool || value is System.IConvertible) material.SetFloat(name,(float)V.ToNumber(value));
            }
        }
        internal static void UseHostTextureCoordinates(Material material)
        {
            if (material.HasProperty("_GreaFragmentTopLeft")) material.SetFloat("_GreaFragmentTopLeft", 0);
        }
    }
}
