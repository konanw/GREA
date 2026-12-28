using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    // The game's own effect on a Spine skeleton: its Unity material, with the properties a script sets while it plays.
    [AddComponentMenu("")]
    public sealed class CreatorSpineMaterial : MonoBehaviour
    {
        CreatorSpinePlayback playback;
        Material effect;
        object source, revision;

        internal static void Bind(CreatorSpinePlayback playback, object source)
        {
            var binding = playback.GetComponent<CreatorSpineMaterial>();
            var template = CreatorSpriteMaterial.Template(source, out var shader);
            // A Creator built-in effect: the material of the skeleton's own atlas draws it.
            if (!shader) { if (binding) binding.Release(); return; }
            if (!binding) binding = playback.gameObject.AddComponent<CreatorSpineMaterial>();
            binding.playback = playback;
            if (!binding.effect || binding.effect.shader != shader) {
                if (binding.effect) Destroy(binding.effect);
                binding.effect = template ? new Material(template) : new Material(shader);
            }
            binding.source = source;
            binding.Refresh(true);
            playback.SetMaterial(binding.effect);
        }

        void LateUpdate() => Refresh(false);

        void Refresh(bool force)
        {
            if (!effect || V.IsNullish(source)) return;
            object next = V.Index(source, "__propRevision");
            if (!force && V.StrictEqual(next, revision)) return;
            revision = next;
            CreatorSpriteMaterial.ApplyProperties(effect, source);
        }

        void Release()
        {
            if (playback) playback.SetMaterial(null);
            if (effect) Destroy(effect);
            effect = null; source = null;
        }

        void OnDestroy() { if (effect) Destroy(effect); }
    }
}
