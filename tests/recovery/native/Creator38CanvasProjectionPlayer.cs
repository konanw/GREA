using System;
using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;
using Grea;
using V = @@VALUE@@;

public sealed class Creator38CanvasProjectionPlayer : MonoBehaviour
{
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void Begin() { new GameObject("source canvas projection test").AddComponent<Creator38CanvasProjectionPlayer>(); }

    static void Near(float actual,float expected,string label) {
        if(Mathf.Abs(actual-expected)>.51f)throw new Exception(label+" expected="+expected+" actual="+actual);
    }
    static GameObject ImageNode(Transform parent,string name,Color color,float y) {
        var go=new GameObject(name,typeof(RectTransform),typeof(Image));
        go.transform.SetParent(parent,false);
        var rect=(RectTransform)go.transform;rect.anchorMin=rect.anchorMax=rect.pivot=new Vector2(.5f,.5f);
        rect.sizeDelta=new Vector2(20,20);rect.anchoredPosition=new Vector2(0,y);
        go.GetComponent<Image>().color=color;return go;
    }
    static bool Hit(GameObject target,Vector2 position) {
        var results=new List<RaycastResult>();EventSystem.current.RaycastAll(new PointerEventData(EventSystem.current){position=position},results);
        return results.Exists(hit=>hit.gameObject==target);
    }
    static Color Pixel(Camera camera,RenderTexture target,int x,int y) {
        var previous=RenderTexture.active;RenderTexture.active=target;GL.Clear(true,true,Color.black);
        camera.Render();RenderTexture.active=target;
        var image=new Texture2D(target.width,target.height,TextureFormat.RGB24,false);
        image.ReadPixels(new Rect(0,0,target.width,target.height),0,0);image.Apply();
        var color=image.GetPixel(x,y);Destroy(image);RenderTexture.active=previous;return color;
    }
    IEnumerator Start() {
        yield return null;
        var target=new RenderTexture(240,520,24,RenderTextureFormat.ARGB32);target.Create();
        try {
            CreatorCanvasProjection.SetOutput(target);SourceEngineInput.SyncViewport();
            object view=V.Index((object)V.GlobalValue("cc"),"view");
            V.InvokeMember(view,"setDesignResolutionSize",new object[]{240,400,2});
            var root=new GameObject("default source Canvas",typeof(RectTransform),typeof(Canvas),typeof(GraphicRaycaster));
            var canvas=root.GetComponent<Canvas>();
            var inside=ImageNode(root.transform,"inside design",Color.red,0);
            var outside=ImageNode(root.transform,"outside design",Color.green,225);
            CreatorCanvasProjection.Attach(root.transform);
            Canvas.ForceUpdateCanvases();
            var camera=canvas.worldCamera;
            if(!camera || !EventSystem.current)throw new Exception("Canvas input context is unavailable");
            var modern=camera.pixelRect;
            Near(modern.x,0,"modern x");Near(modern.y,0,"modern y");Near(modern.width,240,"modern width");Near(modern.height,520,"modern height");
            Near(camera.orthographicSize,260,"modern ortho half height");
            var center=Pixel(camera,target,120,260);var margin=Pixel(camera,target,120,485);
            if(center.r<.8f || margin.g<.8f || !Hit(inside,new Vector2(120,260)) || !Hit(outside,new Vector2(120,485)))
                throw new Exception("Modern source Canvas must draw and raycast in its full window");
            CreatorCanvasProjection.Apply(1,1,0,60,240,400);
            Canvas.ForceUpdateCanvases();
            var legacy=camera.pixelRect;
            Near(legacy.y,60,"legacy y");Near(legacy.height,400,"legacy height");Near(camera.orthographicSize,200,"legacy ortho half height");
            margin=Pixel(camera,target,120,485);
            if(margin.g>.1f || Hit(outside,new Vector2(120,485)))throw new Exception("Legacy Canvas viewport clipping changed");
            Debug.Log("CREATOR38_CANVAS_PROJECTION_PASS requestedTarget=240x520 actualTarget="+target.width+"x"+target.height+
                      " design=240x400 screen="+Screen.width+"x"+Screen.height+" dpi="+Screen.dpi+
                      " modernRect="+modern+" legacyRect="+legacy+" modernOutsidePixel=green legacyOutsidePixel=black");
            Application.Quit(0);
        } catch(Exception error) {Debug.LogError("CREATOR38_CANVAS_PROJECTION_FAIL "+error);Application.Quit(1);}
    }
}
