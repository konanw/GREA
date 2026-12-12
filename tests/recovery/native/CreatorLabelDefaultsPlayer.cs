using System;
using System.Collections;
using UnityEngine;
using UnityEngine.UI;
using Grea;
using V = @@VALUE@@;

public sealed class CreatorLabelDefaultsPlayer : MonoBehaviour
{
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void Begin() { new GameObject("source label defaults test").AddComponent<CreatorLabelDefaultsPlayer>(); }
    IEnumerator Start()
    {
        yield return null;
        try {
            Debug.Log("CREATOR_LABEL_TEST_DISPLAY screen="+Screen.width+"x"+Screen.height+" dpi="+Screen.dpi);
            // A saved source component can omit default fields while retaining
            // its native identity, including for a class inherited from Label.
            var go=new GameObject("source label",typeof(RectTransform),typeof(Text),typeof(RecoveredSourceNode));
            var rect=(RectTransform)go.transform;rect.sizeDelta=new Vector2(80,30);
            var text=go.GetComponent<Text>();text.font=Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            var node=go.GetComponent<RecoveredSourceNode>();node.sourceId="fixture:label-node";
            node.components=new[]{new RecoveredSourceNode.Binding {
                id="fixture:label-node#component",type="cc.Label",native=text,nativeDefaults=true,enabled=true
            }};
            SourceSceneLifecycle.Attach(go);
            var label=SourceSceneLifecycle.Components(go,"cc.Label",false,false);
            if(V.IsNullish(label))throw new Exception("Source label unavailable");
            V.WriteProperty(label,"fontSize",16);
            V.WriteProperty(label,"string","A");float shortWidth=rect.rect.width;
            V.WriteProperty(label,"string","A considerably longer source label");float longWidth=rect.rect.width;
            if(longWidth<=shortWidth+20 || text.horizontalOverflow!=HorizontalWrapMode.Overflow)
                throw new Exception("Default source label did not resize: "+shortWidth+" -> "+longWidth+" mode="+text.horizontalOverflow);
            V.WriteProperty(label,"overflow",1);rect.SetSizeWithCurrentAnchors(RectTransform.Axis.Horizontal,48);
            V.WriteProperty(label,"string","An explicitly clamped longer label");
            if(Mathf.Abs(rect.rect.width-48)>.01f || text.verticalOverflow!=VerticalWrapMode.Truncate)
                throw new Exception("Explicit clamp did not retain its width");
            V.WriteProperty(label,"overflow",0);
            if(rect.rect.width<=48 || text.horizontalOverflow!=HorizontalWrapMode.Overflow)
                throw new Exception("Restored default overflow did not resize");
            Debug.Log("CREATOR_LABEL_DEFAULTS_PASS");Application.Quit(0);
        } catch(Exception error) {Debug.LogError("CREATOR_LABEL_DEFAULTS_FAIL "+error);Application.Quit(1);}
    }
}
