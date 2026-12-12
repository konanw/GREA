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
        void OnDisable() { SourceEngineNodes.ReleaseInput(gameObject); }
        internal bool Owns(Transform child) => area && area.transform==child;
        public void OnPointerDown(PointerEventData e){ if(e.pointerId<0)SourceEngineNodes.Pointer(gameObject,4,e);SourceEngineNodes.Pointer(gameObject,0,e); }
        public void OnPointerUp(PointerEventData e){ if(e.pointerId<0)SourceEngineNodes.Pointer(gameObject,8,e);
            var hit=e.pointerCurrentRaycast.gameObject;bool inside=hit && (hit==gameObject || hit.transform.IsChildOf(transform));
            SourceEngineNodes.Pointer(gameObject,inside?2:3,e); }
        public void OnPointerMove(PointerEventData e){ if(e.pointerId<0)SourceEngineNodes.Pointer(gameObject,5,e); }
        public void OnDrag(PointerEventData e){SourceEngineNodes.Pointer(gameObject,1,e);}
        public void OnPointerEnter(PointerEventData e){if(e.pointerId<0)SourceEngineNodes.Pointer(gameObject,6,e);}
        public void OnPointerExit(PointerEventData e){if(e.pointerId<0)SourceEngineNodes.Pointer(gameObject,7,e);}
        public void OnScroll(PointerEventData e){SourceEngineNodes.Pointer(gameObject,9,e);}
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
