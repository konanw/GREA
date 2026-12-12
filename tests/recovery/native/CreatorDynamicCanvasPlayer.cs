using System;
using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;
using Grea;
using V = @@VALUE@@;

public sealed class CreatorDynamicCanvasPlayer : MonoBehaviour
{
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void Begin() { new GameObject("source canvas input test").AddComponent<CreatorDynamicCanvasPlayer>(); }

    IEnumerator Start()
    {
        {
            var module = V.InvokeMember(Creator38Startup.Modules, "run", new object[] { "entry" });
            var result = V.Index(module, "result");
            var canvasNode = SourceEngineNodes.NativeNode(V.Index(result, "canvas"));
            var buttonNode = SourceEngineNodes.NativeNode(V.Index(result, "button"));
            var canvas = canvasNode.GetComponent<Canvas>();
            var raycaster = canvasNode.GetComponent<GraphicRaycaster>();
            if (!canvas || !raycaster || !raycaster.enabled || canvasNode.GetComponents<GraphicRaycaster>().Length != 1)
                throw new Exception("Dynamic source Canvas is missing its raycaster");
            // Existing authored settings must survive reattachment and cannot create duplicates.
            var authored = new GameObject("authored Canvas", typeof(RectTransform), typeof(Canvas), typeof(GraphicRaycaster));
            var authoredCanvas = authored.GetComponent<Canvas>();
            var authoredRaycaster = authored.GetComponent<GraphicRaycaster>();
            authoredRaycaster.enabled = false;
            CreatorComponentState.AttachNative("cc.Canvas", authored, authoredCanvas);
            CreatorComponentState.AttachNative("cc.Canvas", authored, authoredCanvas);
            if (authored.GetComponents<GraphicRaycaster>().Length != 1 || authoredRaycaster.enabled)
                throw new Exception("Existing authored raycaster was replaced or enabled");
            Destroy(authored);
            CreatorCanvasProjection.Apply(1, 1, 0, 0, Screen.width, Screen.height);
            yield return null;
            Canvas.ForceUpdateCanvases();
            yield return null;
            if (!EventSystem.current || !canvas.worldCamera) throw new Exception("Canvas input context unavailable");
            var rect = (RectTransform)buttonNode.transform;
            var corners = new Vector3[4];
            rect.GetWorldCorners(corners);
            var position = RectTransformUtility.WorldToScreenPoint(canvas.worldCamera, (corners[0] + corners[2]) * .5f);
            var data = new PointerEventData(EventSystem.current) { position = position };
            var hits = new List<RaycastResult>();
            EventSystem.current.RaycastAll(data, hits);
            if (!hits.Exists(hit => hit.gameObject && (hit.gameObject == buttonNode || hit.gameObject.transform.IsChildOf(buttonNode.transform))))
                throw new Exception("Dynamic source button is absent from the EventSystem raycast at " + position + " hits=" + hits.Count);
            Debug.Log("CREATOR_DYNAMIC_CANVAS_RAYCAST_PASS");
            Application.Quit(0);
        }
    }
}
