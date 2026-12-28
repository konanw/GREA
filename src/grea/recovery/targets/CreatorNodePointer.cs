using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace Grea
{
    [DisallowMultipleComponent]
    public sealed class CreatorNodePointer : MonoBehaviour, IPointerDownHandler, IPointerUpHandler, IPointerMoveHandler,
        IPointerEnterHandler, IPointerExitHandler, IDragHandler, IScrollHandler
    {
        [SerializeField] Graphic graphic;
        [SerializeField] GameObject area;
        [SerializeField] bool previousRaycast, listening;
        public void SetListening(bool value) {
            if(value==listening)return;
            listening=value;
            if(value) {
                graphic=GetComponent<Graphic>();
                if(graphic){previousRaycast=graphic.raycastTarget;graphic.raycastTarget=true;}
                else if(!area && transform is RectTransform){
                    area=new GameObject("Source pointer area",typeof(RectTransform),typeof(CreatorNodePointerArea),typeof(LayoutElement));
                    area.hideFlags=HideFlags.DontSave;
                    area.GetComponent<LayoutElement>().ignoreLayout=true;
                    var rt=(RectTransform)area.transform;rt.SetParent(transform,false);rt.SetAsFirstSibling();
                    rt.anchorMin=Vector2.zero;rt.anchorMax=Vector2.one;rt.offsetMin=rt.offsetMax=Vector2.zero;
                    var image=area.GetComponent<Image>();image.color=Color.clear;image.canvasRenderer.cullTransparentMesh=false;
                }
            }else if(graphic)graphic.raycastTarget=previousRaycast;
            if(area)area.SetActive(value);
            enabled=value;
        }
        void OnDisable() { SourceEngineNodes.ReleaseInput(gameObject); control = drag = null; dragging = false; }
        // Whether a touch goes on to what lies behind this node, for tools that look for what a tap reaches.
        public bool PassesTouch => SourceEngineNodes.PassesTouch(gameObject);
        internal bool Owns(Transform child) => area && area.transform==child;
        public void OnPointerDown(PointerEventData e){ if(e.pointerId<0)SourceEngineNodes.Pointer(gameObject,4,e);SourceEngineNodes.Pointer(gameObject,0,e); PressControls(e); }
        public void OnPointerUp(PointerEventData e){ if(e.pointerId<0)SourceEngineNodes.Pointer(gameObject,8,e);
            var hit=e.pointerCurrentRaycast.gameObject;bool inside=hit && (hit==gameObject || hit.transform.IsChildOf(transform));
            SourceEngineNodes.Pointer(gameObject,inside?2:3,e); ReleaseControls(e); }
        public void OnPointerMove(PointerEventData e){ if(e.pointerId<0)SourceEngineNodes.Pointer(gameObject,5,e); }
        public void OnDrag(PointerEventData e){DragControls(e);SourceEngineNodes.Pointer(gameObject,1,e);}
        public void OnPointerEnter(PointerEventData e){if(e.pointerId<0)SourceEngineNodes.Pointer(gameObject,6,e);}
        public void OnPointerExit(PointerEventData e){if(e.pointerId<0)SourceEngineNodes.Pointer(gameObject,7,e);}
        public void OnScroll(PointerEventData e)
        {
            SourceEngineNodes.Pointer(gameObject,9,e);
            FindControls(e);
            for (var node = drag ? drag.transform : null; node; node = node.parent) if (Send<IScrollHandler>(node.gameObject, c => c.OnScroll(e))) break;
            control = drag = null;
        }

        // Unity gives a press to the front object only. In Creator the controls below hear of it as well: a scroll view hears
        // the touches of everything inside it, and a listener that does not swallow lets a touch go on to what lies behind it.
        static readonly List<RaycastResult> found = new List<RaycastResult>();
        GameObject control, drag;
        bool dragging;

        static bool Send<T>(GameObject target, System.Action<T> call) where T : IEventSystemHandler
        {
            bool any = false;
            if (!target || !target.activeInHierarchy) return false;
            foreach (var item in target.GetComponents<T>()) {
                if (item is CreatorNodePointer || item is Behaviour behaviour && !behaviour.isActiveAndEnabled) continue;
                call(item);
                any = true;
            }
            return any;
        }

        static bool Has<T>(Transform node) where T : IEventSystemHandler => Send<T>(node.gameObject, _ => {});

        void FindControls(PointerEventData e)
        {
            control = drag = null;
            dragging = false;
            if (!EventSystem.current) return;
            found.Clear();
            EventSystem.current.RaycastAll(e, found);
            bool reached = false;
            foreach (var hit in found) {
                if (!reached && !hit.gameObject.transform.IsChildOf(transform)) continue;
                reached = true;
                bool stops = false;
                for (var node = hit.gameObject.transform; node; node = node.parent) {
                    // What sits on this node gets its events from Unity.
                    if (node != transform) {
                        if (!control && Has<IPointerDownHandler>(node)) { control = node.gameObject; stops = true; }
                        if (!drag && Has<IDragHandler>(node)) drag = node.gameObject;
                    }
                    if (node.TryGetComponent<CreatorNodePointer>(out var listener) && listener.isActiveAndEnabled && !listener.PassesTouch) stops = true;
                }
                if (stops || drag) break;
            }
        }

        void PressControls(PointerEventData e)
        {
            FindControls(e);
            Send<IPointerDownHandler>(control, c => c.OnPointerDown(e));
            Send<IInitializePotentialDragHandler>(drag, c => c.OnInitializePotentialDrag(e));
        }

        void DragControls(PointerEventData e)
        {
            if (!drag) return;
            if (!dragging) {
                dragging = true;
                // Scrolling takes the touch away from what is inside the scroll view.
                if (drag.GetComponent<ScrollRect>()) {
                    SourceEngineNodes.CancelTouches(drag.transform, e);
                    if (control && control != drag && control.transform.IsChildOf(drag.transform)) {
                        Send<IPointerUpHandler>(control, c => c.OnPointerUp(e));
                        control = null;
                    }
                }
                Send<IBeginDragHandler>(drag, c => c.OnBeginDrag(e));
            }
            Send<IDragHandler>(drag, c => c.OnDrag(e));
        }

        void ReleaseControls(PointerEventData e)
        {
            var pressed = control;
            Send<IPointerUpHandler>(pressed, c => c.OnPointerUp(e));
            if (dragging) Send<IEndDragHandler>(drag, c => c.OnEndDrag(e));
            FindControls(e);
            if (pressed && pressed == control) Send<IPointerClickHandler>(pressed, c => c.OnPointerClick(e));
            control = drag = null;
            dragging = false;
        }
    }

    internal sealed class CreatorNodePointerArea : Image
    {
        readonly List<Graphic> descendants = new List<Graphic>();

        public override bool Raycast(Vector2 point, Camera eventCamera)
        {
            var owner = transform.parent;
            if (!owner || !base.Raycast(point, eventCamera)) return false;
            owner.GetComponentsInChildren(false, descendants);
            foreach (var graphic in descendants)
            {
                if (graphic == this || graphic.transform == owner || !graphic.isActiveAndEnabled ||
                    !graphic.raycastTarget || graphic.depth < 0)
                    continue;

                var canvas = graphic.canvas;
                var camera = canvas && canvas.renderMode == RenderMode.ScreenSpaceOverlay
                    ? null : canvas && canvas.worldCamera ? canvas.worldCamera : eventCamera;
                if (!RectTransformUtility.RectangleContainsScreenPoint(graphic.rectTransform, point, camera)) continue;

                var target = ExecuteEvents.GetEventHandler<IPointerDownHandler>(graphic.gameObject) ??
                             ExecuteEvents.GetEventHandler<IBeginDragHandler>(graphic.gameObject);
                if (!target || target.transform == owner || !target.transform.IsChildOf(owner)) continue;
                // Creator gives a hit descendant priority over its ancestor. A
                // sort queue can keep a culled source Graphic active for input.
                if (graphic.Raycast(point, camera)) return false;
            }
            return true;
        }
    }
}
