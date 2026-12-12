using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using Grea.StaticSortQueueProxy;
using TMPro;
using UnityEngine;
using UnityEngine.UI;

namespace Grea
{
    // The Creator 2.4 extension sorts the render leaves in this scope. The
    // original scene hierarchy remains the owner of layout and pointer events.
    [AddComponentMenu("")]
    [DisallowMultipleComponent]
    public sealed class Creator24SortRoot : MonoBehaviour
    {
        sealed class RendererResources
        {
            internal Texture texture;
            internal Material material;
        }

        static readonly List<Creator24SortRoot> roots = new List<Creator24SortRoot>();
        static readonly ConditionalWeakTable<CanvasRenderer, RendererResources> rendererResources =
            new ConditionalWeakTable<CanvasRenderer, RendererResources>();
        internal static Func<GameObject,bool> IsPresentationChild;
        internal static bool HasActiveQueues => roots.Count > 0;
        Queue queue;

        internal static void SetRendererResources(CanvasRenderer renderer, Texture texture, Material material)
        {
            var resources = rendererResources.GetOrCreateValue(renderer);
            resources.texture = texture;
            resources.material = material;
        }

        void OnEnable()
        {
            if (!Application.isPlaying) return;
            if (roots.Count == 0)
            {
                // Initialize the native layout, clip and graphic update before
                // registering our pass. SortRoot can precede the first Graphic.
                _ = CanvasUpdateRegistry.instance;
                Canvas.preWillRenderCanvases += BeforeCanvasRebuild;
                Canvas.willRenderCanvases += PresentQueues;
            }
            roots.Add(this);
        }

        void OnDisable()
        {
            ReleaseQueue();
            if (!roots.Remove(this) || roots.Count > 0) return;
            Canvas.preWillRenderCanvases -= BeforeCanvasRebuild;
            Canvas.willRenderCanvases -= PresentQueues;
        }

        void ReleaseQueue()
        {
            queue?.Dispose();
            queue = null;
        }

        static void BeforeCanvasRebuild()
        {
            foreach (var root in roots) root.queue?.RestoreSources();
        }

        static void PresentQueues()
        {
            foreach (var root in roots)
            {
                if (!root.OwnsQueue()) root.ReleaseQueue();
                else if (root.queue == null) root.queue = new Queue(root);
            }
            foreach (var root in roots) root.queue?.Present();
        }

        bool OwnsQueue()
        {
            if (TryGetComponent<Canvas>(out var ownCanvas) && ownCanvas.isActiveAndEnabled) return true;
            for (var parent = transform.parent; parent; parent = parent.parent)
            {
                if (parent.TryGetComponent<Creator24SortRoot>(out var owner) && owner.isActiveAndEnabled) return false;
                if (parent.TryGetComponent<Canvas>(out var canvas) && canvas.isActiveAndEnabled) return true;
            }
            return false;
        }

        sealed class Queue : IDisposable
        {
            sealed class Slot
            {
                internal readonly List<Slot> children = new List<Slot>();
                internal RectTransform target;
                internal Graphic graphic;
                internal NativeStaticSortQueueProxyGraphic proxy;
                internal Mesh mesh;
                internal RectMask2D sourceRectMask, rectMask;
                internal CreatorStencilMask sourceStencil, stencil;
                internal double order;
                internal int visit;
                internal bool suppressed, sourceCull;

                internal void RestoreSource()
                {
                    if (suppressed && graphic) graphic.canvasRenderer.cull = sourceCull;
                    suppressed = false;
                }
            }

            readonly Creator24SortRoot owner;
            readonly RectTransform presentation;
            readonly Dictionary<Component,Slot> slots = new Dictionary<Component,Slot>();
            readonly List<Slot> top = new List<Slot>();
            readonly List<Component> retired = new List<Component>();
            readonly List<Graphic> graphics = new List<Graphic>();
            readonly List<ProxyGraphicBinding> input = new List<ProxyGraphicBinding>();
            readonly NativeSortQueueGeometry geometry = new NativeSortQueueGeometry();
            bool presenting;
            int visit;

            internal Queue(Creator24SortRoot root)
            {
                owner = root;
                presentation = NewRect("Creator sort queue");
                presentation.gameObject.layer = root.gameObject.layer;
                presentation.SetParent(root.transform, false);
                presentation.gameObject.AddComponent<LayoutElement>().ignoreLayout = true;
            }

            static RectTransform NewRect(string name)
            {
                var node = new GameObject(name, typeof(RectTransform)) { hideFlags = HideFlags.DontSave };
                return (RectTransform)node.transform;
            }

            internal void RestoreSources()
            {
                foreach (var slot in slots.Values) slot.RestoreSource();
            }

            internal void Present()
            {
                if (presenting) return;
                presenting = true;
                try
                {
                    foreach (var slot in slots.Values) slot.visit = -1;
                    top.Clear();
                    input.Clear();
                    visit = 0;
                    foreach (Transform child in owner.transform)
                        Collect(child, top, 0, false);
                    if (presentation.GetSiblingIndex() != owner.transform.childCount - 1) presentation.SetAsLastSibling();
                    Draw(top, presentation);

                    retired.Clear();
                    foreach (var pair in slots)
                        if (pair.Value.visit < 0) retired.Add(pair.Key);
                    foreach (var key in retired)
                    {
                        Release(slots[key]);
                        slots.Remove(key);
                    }
                    NativeStaticSortQueueProxyRaycaster.Register(owner, input);
                }
                finally { presenting = false; }
            }

            void Collect(Transform node, List<Slot> group, double previousOrder, bool parentPresentation)
            {
                if (!node.gameObject.activeInHierarchy || node == presentation || node.GetComponent<Canvas>()) return;
                if (node.TryGetComponent<NativeStaticSortQueueProxyPresenter>(out var baked) && baked.isActiveAndEnabled) return;
                bool decoration = parentPresentation || IsPresentationChild?.Invoke(node.gameObject) == true;
                double order = decoration ? previousOrder : Creator24SortOrder.Of(node.gameObject);
                if (node.TryGetComponent<Mask>(out var mask) && mask.IsActive() && mask.graphic && mask.graphic.isActiveAndEnabled)
                    group = Append(group, mask, order, mask.graphic).children;
                else
                {
                    if (node.TryGetComponent<RectMask2D>(out var rectMask) && rectMask.IsActive())
                        group = Append(group, rectMask, order).children;
                    else if (node.TryGetComponent<Creator24SortRoot>(out var root) && root.isActiveAndEnabled)
                        group = Append(group, root, order).children;

                    node.GetComponents(graphics);
                    foreach (var graphic in graphics)
                        if (graphic.isActiveAndEnabled && !(graphic is NativeStaticSortQueueProxyGraphic))
                            Append(group, graphic, order, graphic);
                }
                foreach (Transform child in node) Collect(child, group, order, decoration);
            }

            Slot Append(List<Slot> group, Component source, double order, Graphic graphic = null)
            {
                if (!slots.TryGetValue(source, out var slot))
                {
                    var target = NewRect(source.gameObject.name);
                    target.gameObject.SetActive(false);
                    slot = new Slot { target = target, graphic = graphic };
                    if (graphic)
                    {
                        target.gameObject.AddComponent<CanvasGroup>();
                        // uGUI 2 Graphic requires only RectTransform; without its own CanvasRenderer the proxy
                        // throws while drawing and the rest of the queue is neither drawn nor hit-tested.
                        target.gameObject.AddComponent<CanvasRenderer>();
                        slot.proxy = target.gameObject.AddComponent<NativeStaticSortQueueProxyGraphic>();
                        slot.proxy.sourceGraphic = graphic;
                        slot.proxy.raycastTarget = false;
                        slot.mesh = new Mesh { hideFlags = HideFlags.DontSave };
                        slot.mesh.MarkDynamic();
                    }
                    if (source is CreatorStencilMask stencil)
                    {
                        slot.sourceStencil = stencil;
                        slot.stencil = target.gameObject.AddComponent<CreatorStencilMask>();
                        slot.stencil.showMaskGraphic = stencil.showMaskGraphic;
                    }
                    else if (source is Mask mask)
                        target.gameObject.AddComponent<Mask>().showMaskGraphic = mask.showMaskGraphic;
                    if (source is RectMask2D rectMask)
                    {
                        slot.sourceRectMask = rectMask;
                        slot.rectMask = target.gameObject.AddComponent<RectMask2D>();
                    }
                    slots.Add(source, slot);
                }
                slot.target.gameObject.layer = source.gameObject.layer;
                if (slot.stencil) slot.stencil.SetHitShape(slot.sourceStencil.Shape, slot.sourceStencil.Inverted);
                if (slot.rectMask)
                {
                    if (slot.rectMask.padding != slot.sourceRectMask.padding) slot.rectMask.padding = slot.sourceRectMask.padding;
                    if (slot.rectMask.softness != slot.sourceRectMask.softness) slot.rectMask.softness = slot.sourceRectMask.softness;
                }
                slot.children.Clear();
                slot.order = double.IsNaN(order) ? 0 : order;
                slot.visit = visit++;
                group.Add(slot);
                return slot;
            }

            static int Compare(Slot left, Slot right)
            {
                int order = left.order.CompareTo(right.order);
                return order != 0 ? order : left.visit.CompareTo(right.visit);
            }

            void Draw(List<Slot> group, RectTransform parent)
            {
                group.Sort(Compare);
                for (int index = 0; index < group.Count; index++)
                {
                    var slot = group[index];
                    if (slot.target.parent != parent) slot.target.SetParent(parent, false);
                    if (slot.target.GetSiblingIndex() != index) slot.target.SetSiblingIndex(index);
                    if (!slot.target.gameObject.activeSelf) slot.target.gameObject.SetActive(true);
                    if (slot.graphic) DrawGraphic(slot);
                    if (slot.rectMask)
                        geometry.UpdateHitRect((RectTransform)slot.sourceRectMask.transform, slot.target);
                    if (slot.children.Count > 0) Draw(slot.children, slot.target);
                    if (slot.rectMask) slot.rectMask.PerformClipping();
                }
            }

            void DrawGraphic(Slot slot)
            {
                var source = slot.graphic;
                // uGUI 2 no longer adds a CanvasRenderer for a Graphic; one without it draws nothing, so its
                // proxy draws nothing either (reading canvasRenderer would throw every frame).
                if (!source.TryGetComponent<CanvasRenderer>(out var renderer))
                {
                    slot.proxy.ApplyRuntime(slot.mesh, null, null, false, Color.clear, 0f);
                    return;
                }
                geometry.UpdateHitRect(source.rectTransform, slot.target);
                geometry.CopyMesh(renderer.GetMesh(), source.transform, slot.target, slot.mesh);
                slot.proxy.canvasRenderer.cullTransparentMesh = renderer.cullTransparentMesh;
                // TMP sends its shared font material directly to CanvasRenderer. Graphic's
                // default material and white texture do not describe these glyph meshes.
                Material fontMaterial = source is TMP_Text text ? text.fontSharedMaterial :
                    source is TMP_SubMeshUI subMesh ? subMesh.sharedMaterial : null;
                bool fontGraphic = source is TMP_Text || source is TMP_SubMeshUI;
                // A pooled TMP submesh can still be active after releasing its shared material.
                // Its material getter would try to instantiate that missing material.
                Texture texture = fontGraphic ? (fontMaterial ? fontMaterial.mainTexture : null) : source.mainTexture;
                Material material = fontGraphic ? fontMaterial : source.material;
                if (rendererResources.TryGetValue(renderer, out var resources))
                {
                    texture = resources.texture;
                    material = resources.material;
                }
                bool visible = !fontGraphic || material;
                slot.proxy.ApplyRuntime(slot.mesh, texture, material, visible, renderer.GetColor(), renderer.GetInheritedAlpha());
                slot.sourceCull = renderer.cull;
                slot.suppressed = true;
                renderer.cull = true;
                if (visible && source.raycastTarget)
                    input.Add(new ProxyGraphicBinding { sourceGraphic = source, proxyGraphics = new[] { slot.proxy } });
            }

            static void Release(Slot slot)
            {
                slot.RestoreSource();
                if (slot.target)
                {
                    slot.target.gameObject.SetActive(false);
                    Destroy(slot.target.gameObject);
                }
                if (slot.mesh) Destroy(slot.mesh);
            }

            public void Dispose()
            {
                NativeStaticSortQueueProxyRaycaster.Unregister(owner);
                foreach (var slot in slots.Values) Release(slot);
                if (presentation) Destroy(presentation.gameObject);
            }
        }
    }
}
