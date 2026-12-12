using System;
using UnityEngine;

namespace Grea
{
    [DisallowMultipleComponent]
    public sealed class RecoveredSourceNode : MonoBehaviour
    {
        [Serializable] public sealed class Field
        {
            public string name, storage, kind, elementKind, mode, reference;
            public string[] references;
            public FieldLeaf[] leaves;
        }
        [Serializable] public sealed class FieldLeaf
        {
            public int index;
            public string name, storage, kind, reference;
        }
        [Serializable] public sealed class Binding
        {
            public string id, type, barSprite, text;
            [SerializeReference] public CreatorAuthored authored;
            public bool nativeDefaults;
            public enum AssetField { None, Sprite, AudioClip, SkeletonData, Font, MaskFrame }
            public AssetField nativeAssetField;
            public Vector2 originalFrameSize;
            public string NativeAssetProperty => nativeAssetField switch {
                AssetField.Sprite => "spriteFrame", AssetField.MaskFrame => "spriteFrame", AssetField.Font => "font",
                AssetField.AudioClip => "clip", AssetField.SkeletonData => "skeletonData", _ => null
            };

            // The editable Unity component owns this value even when the Inspector clears it.
            public bool ReadNativeAsset(string property, out UnityEngine.Object asset)
            {
                asset = null;
                switch (nativeAssetField) {
                    case AssetField.Sprite when property == "spriteFrame" && native is UnityEngine.UI.Image image:
                        asset = image.sprite; return true;
                    case AssetField.MaskFrame when property == "spriteFrame" && native is Component mask:
                        asset = mask.GetComponent<UnityEngine.UI.Image>()?.sprite; return true;
                    case AssetField.Font when property == "font" && native is TMPro.TMP_Text bitmap:
                        asset = bitmap.font; return true;
                    case AssetField.Font when property == "font" && native is UnityEngine.UI.Text label:
                        asset = label.font; return true;
                    case AssetField.AudioClip when property == "clip" && native is AudioSource audio:
                        asset = audio.clip; return true;
                    case AssetField.SkeletonData when property == "skeletonData" && native is CreatorSpinePlayback spine:
                        asset = spine.SkeletonData; return true;
                    default: return false;
                }
            }
            public UnityEngine.Object native;
            public Field[] fields;
            public NativeStaticLayoutCompletion.WidgetSlot widget;
            public bool enabled, bold, reverse;
            public int horizontalAlign, verticalAlign, alignMode, progressMode;
            public float fontSize, progress, totalLength, top;
        }
        public string sourceId, nodeUuid, sourceName;
        public bool sourceNameKnown;
        public int zIndex, sourceGroupIndex;
        public long sourceLayer = 1L << 30;
        public float sourceSkewX, sourceSkewY;
        public bool sourceIs3D;
        public Transform[] sourceChildren = Array.Empty<Transform>();
        public Color32 sourceColor = Color.white;
        public byte sourceOpacity = 255;
        public Binding[] components = Array.Empty<Binding>();

        void OnEnable() { SourceSceneLifecycle.HierarchyChanged(this); }
        void OnDisable() { SourceSceneLifecycle.HierarchyChanged(this); }
        void OnDestroy() { SourceSceneLifecycle.Remove(this); }
    }
}
