using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;
using Grea.StaticSortQueueProxy;

namespace Grea
{
    internal static class CreatorSubtreeCamera
    {
        internal static CameraClearFlags ClearMode(int flags)
        {
            if ((flags & 1) != 0) return CameraClearFlags.SolidColor;
            return (flags & 6) != 0 ? CameraClearFlags.Depth : CameraClearFlags.Nothing;
        }

        internal static void Render(Camera camera, GameObject root, float zoom, int flags, Color background)
        {
            if (!camera) return;
            var target=camera.targetTexture;
            var canvas=camera.GetComponentInParent<Canvas>();
            var reference=canvas ? canvas.rootCanvas.worldCamera : null;
            var hidden=new Dictionary<CanvasRenderer,bool>();
            var disabled=new List<Renderer>();
            bool Includes(Transform source) => !root || source.IsChildOf(root.transform);
            void Filter()
            {
                if (!root) return;
                foreach(var graphic in Object.FindObjectsByType<Graphic>(FindObjectsSortMode.None)) {
                    Graphic owner=graphic;
                    if (graphic is NativeStaticSortQueueProxyGraphic proxy && proxy.sourceGraphic) owner=proxy.sourceGraphic;
                    if (Includes(owner.transform)) continue;
                    var renderer=graphic.canvasRenderer;
                    if (!hidden.ContainsKey(renderer)) hidden.Add(renderer,renderer.cull);
                    renderer.cull=true;
                }
            }
            var previousTarget=RenderTexture.active;
            var holder=new GameObject("Creator subtree render",typeof(Camera)) {hideFlags=HideFlags.HideAndDontSave};
            var capture=holder.GetComponent<Camera>();
            capture.enabled=false;
            capture.CopyFrom(camera);
            try {
                var cameraTransform=camera.transform;
                float halfHeight=reference && reference.orthographic ? reference.orthographicSize :
                    CreatorRenderOutput.Height*.5f;
                float aspect=target ? (float)target.width/target.height : camera.aspect;
                halfHeight/=Mathf.Max(.0001f,zoom);
                var center=cameraTransform.position;
                var rotation=cameraTransform.rotation;
                var origin=center-rotation*Vector3.forward*100f;
                holder.transform.SetPositionAndRotation(origin,rotation);
                capture.orthographic=true;
                capture.orthographicSize=halfHeight;
                capture.aspect=aspect;
                capture.worldToCameraMatrix=Matrix4x4.Scale(new Vector3(1,1,-1))*Matrix4x4.TRS(origin,rotation,Vector3.one).inverse;
                capture.projectionMatrix=Matrix4x4.Ortho(-halfHeight*aspect,halfHeight*aspect,-halfHeight,halfHeight,0.01f,1000);
                capture.rect=new Rect(0,0,1,1);
                capture.backgroundColor=background;
                capture.clearFlags=ClearMode(flags);
                if (root) foreach(var renderer in Object.FindObjectsByType<Renderer>(FindObjectsSortMode.None)) {
                    if (renderer.forceRenderingOff || Includes(renderer.transform)) continue;
                    disabled.Add(renderer); renderer.forceRenderingOff=true;
                }
                Canvas.ForceUpdateCanvases();
                Canvas.willRenderCanvases+=Filter;
                Filter();
                capture.Render();
            } finally {
                Canvas.willRenderCanvases-=Filter;
                foreach(var pair in hidden) if(pair.Key)pair.Key.cull=pair.Value;
                foreach(var renderer in disabled) if(renderer)renderer.forceRenderingOff=false;
                capture.targetTexture=null;
                Object.Destroy(holder);
                RenderTexture.active=previousTarget;
            }
        }
    }
}
