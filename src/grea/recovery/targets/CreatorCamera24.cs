using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;
using Values = @@NAMESPACE@@.@@ADAPTER@@Array;

namespace Grea
{
    // The canvas of the nodes one node group shows through a camera of its own. Clicks are read through that camera too.
    [AddComponentMenu("")]
    internal sealed class CreatorGroupCanvas : GraphicRaycaster
    {
        internal int Group;
        public override Camera eventCamera => CreatorCamera24.CameraOf(Group);
    }

    // Cameras of Creator 2.4. The camera that shows group 0 is the interface: its picture is the canvas projection. Every
    // other camera shows its groups (cullingMask) as a Unity camera that follows its node, with its own zoom and depth.
    // A node group is a Unity layer; what carries the layer is the canvas its nodes are drawn in.
    internal static class CreatorCamera24
    {
        const int FirstLayer = 8, LastLayer = 31;
        static readonly Values cameras = new Values();
        static readonly List<GameObject> attached = new List<GameObject>();
        static readonly List<CreatorGroupCanvas> canvases = new List<CreatorGroupCanvas>();
        static bool changed;
        static RenderTexture output;

        internal static void Install()
        {
            cameras.Clear(); attached.Clear(); canvases.Clear(); changed = false; output = null;
            SourceEngineNodes.NodeParented = Queue;
            CreatorCanvasProjection.HasOwnCamera = canvas => canvas.GetComponent<CreatorGroupCanvas>();
            V.BindHostPath("cc.Camera.main", null);
            V.BindHostPath("cc.Camera.cameras", cameras);
            V.BindHostPath("cc.Camera.findCamera", V.HostFunction(1, (receiver,args) => {
                if (args.Length == 0 || V.IsNullish(args[0])) return null;
                foreach (object camera in cameras)
                    if (ContainsNode(camera,args[0])) return camera;
                return null;
            }));
        }

        internal static void SetEnabled(object camera,bool enabled)
        {
            if (enabled) cameras.Add(camera);
            else cameras.Remove(camera);
            if (!enabled && CreatorComponentState.Of(camera).As<Camera>() is Camera unity && unity) unity.enabled = false;
            RefreshMain();
        }

        internal static void RefreshMain()
        {
            changed = true;
            object main = null;
            double lowestDepth = double.PositiveInfinity;
            foreach (object camera in cameras) {
                double depth = V.ToNumber(V.Index(camera,"depth"));
                if (depth < lowestDepth) { main = camera; lowestDepth = depth; }
            }
            V.BindHostPath("cc.Camera.main", main);
        }

        internal static bool ContainsNode(object camera,object node)
        {
            uint mask = V.UInt32(V.Index(camera,"cullingMask"));
            uint group = V.UInt32(V.Index(node,"_cullingMask"));
            return unchecked((int)(mask & group)) > 0;
        }

        static uint Mask(object camera) => V.UInt32(V.Index(camera,"cullingMask"));

        // The interface camera, and one that draws into a texture, are not cameras of a group.
        static bool ShowsGroups(object camera) =>
            (Mask(camera) & 1) == 0 && Mask(camera) != 0 && V.IsNullish((object)V.Index(camera,"targetTexture"));

        internal static Camera CameraOf(int group)
        {
            foreach (object camera in cameras)
                if (ShowsGroups(camera) && (Mask(camera) >> group & 1) != 0 && CreatorComponentState.Of(camera).As<Camera>() is Camera unity && unity)
                    return unity;
            return CreatorCanvasProjection.InterfaceCamera;
        }

        static int LayerOf(int group) => group == 0 ? 5 : Mathf.Min(FirstLayer + group - 1, LastLayer);

        static int GroupOf(Transform node)
        {
            for (; node; node = node.parent) {
                var marker = node.GetComponent<RecoveredSourceNode>();
                if (marker && marker.sourceGroupIndex != 0) return marker.sourceGroupIndex;
            }
            return 0;
        }

        // A node entered the tree, changed its group or got a component: its canvas is settled before the next picture.
        internal static void Queue(GameObject node) { if (node) attached.Add(node); }

        static bool Running(Transform node)
        {
            while (node.parent) node = node.parent;
            return SourceEngineNodes.IsSceneNode(node.gameObject);
        }

        static void Settle(Transform node)
        {
            if (!Running(node)) return;
            int group = GroupOf(node);
            var above = node.GetComponentInParent<Canvas>(true);
            if (!above) {
                // Creator draws a node anywhere in the scene; Unity's interface needs a canvas above it.
                if (!node.GetComponentInChildren<Graphic>(true)) return;
                while (node.parent && !SourceEngineNodes.IsSceneNode(node.parent.gameObject) && GroupOf(node.parent) == group) node = node.parent;
                Cover(node, group);
            } else if (CameraOf(group) != CameraOf(CanvasGroupOf(above)) && node.GetComponentInChildren<Graphic>(true)) Cover(node, group);
            foreach (var marker in node.GetComponentsInChildren<RecoveredSourceNode>(true)) {
                if (marker.sourceGroupIndex == 0 || marker.transform == node) continue;
                above = marker.GetComponentInParent<Canvas>(true);
                if (above && CameraOf(marker.sourceGroupIndex) != CameraOf(CanvasGroupOf(above))) Cover(marker.transform, marker.sourceGroupIndex);
            }
        }

        static int CanvasGroupOf(Canvas canvas)
        {
            var own = canvas.GetComponent<CreatorGroupCanvas>();
            return own ? own.Group : GroupOf(canvas.transform);
        }

        static void Cover(Transform node, int group)
        {
            var canvas = node.GetComponent<Canvas>();
            if (!canvas) canvas = node.gameObject.AddComponent<Canvas>();
            if (canvas.isRootCanvas) canvas.renderMode = RenderMode.WorldSpace;
            foreach (var other in node.GetComponents<GraphicRaycaster>()) if (!(other is CreatorGroupCanvas)) other.enabled = false;
            var cover = node.GetComponent<CreatorGroupCanvas>();
            if (!cover) { cover = node.gameObject.AddComponent<CreatorGroupCanvas>(); canvases.Add(cover); }
            cover.Group = group;
            node.gameObject.layer = LayerOf(group);
            changed = true;
        }

        // Before the picture of a frame is taken.
        internal static void Advance()
        {
            if (changed && attached.Count == 0 && canvases.Count == 0) {
                // A camera appeared after the nodes it shows were already in place.
                foreach (var marker in Object.FindObjectsByType<RecoveredSourceNode>(FindObjectsInactive.Include, FindObjectsSortMode.None))
                    if (marker.sourceGroupIndex != 0) attached.Add(marker.gameObject);
            }
            if (attached.Count > 0) {
                var batch = attached.ToArray();
                attached.Clear();
                foreach (var node in batch) if (node) Settle(node.transform);
            }
            var view = CreatorCanvasProjection.SourceViewport;
            // Only a new output is handed on: a test host gives the cameras of the screen a texture of its own.
            bool redirected = output != CreatorRenderOutput.Target;
            output = CreatorRenderOutput.Target;
            foreach (object camera in cameras) {
                if (!(CreatorComponentState.Of(camera).As<Camera>() is Camera unity) || !unity) continue;
                bool shows = ShowsGroups(camera), appears = shows && !unity.enabled;
                if (unity.enabled != shows) { unity.enabled = shows; changed = true; }
                if (!shows) continue;
                if (redirected || appears && output) unity.targetTexture = output;
                float zoom = Mathf.Max(.0001f, (float)V.ToNumber(V.Index(camera,"zoomRatio")));
                unity.orthographic = true;
                unity.orthographicSize = view.height / 2f / zoom * Mathf.Abs(unity.transform.lossyScale.y);
                unity.nearClipPlane = -1000; unity.farClipPlane = 1000;
                if (CreatorCanvasProjection.PixelViewport is Rect pixels && pixels.width > 0) unity.pixelRect = pixels;
            }
            if (!changed) return;
            changed = false;
            canvases.RemoveAll(cover => !cover);
            uint claimed = 0;
            foreach (object camera in cameras) if (ShowsGroups(camera)) {
                int layers = 0;
                for (int group = 1; group < 32; group++) if ((Mask(camera) >> group & 1) != 0) layers |= 1 << LayerOf(group);
                claimed |= Mask(camera);
                CreatorComponentState.Of(camera).As<Camera>().cullingMask = layers;
            }
            // Groups no camera claims belong to the interface.
            int rest = 1 << LayerOf(0);
            foreach (var cover in canvases) {
                if ((claimed >> cover.Group & 1) == 0) rest |= 1 << LayerOf(cover.Group);
                var canvas = cover.GetComponent<Canvas>();
                if (canvas.isRootCanvas) canvas.worldCamera = CameraOf(cover.Group);
            }
            CreatorCanvasProjection.ShowLayers(rest);
        }
    }
}
