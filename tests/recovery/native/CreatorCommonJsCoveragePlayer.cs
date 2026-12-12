using System;
using System.Collections;
using UnityEngine;
using V = @@VALUE@@;

public sealed class CreatorCommonJsCoveragePlayer : MonoBehaviour
{
    public sealed class HostFixture { public string split => "host"; }
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void Begin() { new GameObject("source CommonJS coverage test").AddComponent<CreatorCommonJsCoveragePlayer>(); }
    IEnumerator Start()
    {
        yield return null;
        try {
            if(V.HasGlobal("fixtureLazyCount"))throw new Exception("Unrequested source module executed eagerly");
            object first=V.RequireModule("fixture/lazy.js",null);
            if(V.ToNumber(V.Index(first,"value"))!=42 || V.ToNumber(V.GlobalValue("fixtureLazyCount"))!=1)
                throw new Exception("Source module or relative dependency returned the wrong value");
            V.RequireModule("fixture/lazy.js",null);
            if(V.ToNumber(V.GlobalValue("fixtureLazyCount"))!=1)throw new Exception("Cached source module ran twice");
            V.DefineGlobal("fixtureHost",new HostFixture());
            Debug.Log("CREATOR_COMMONJS_PRIMITIVE "+V.ToStringValue(V.RequireModule("fixture/primitive.js",null)));
            Debug.Log("CREATOR_COMMONJS_COVERAGE_PASS screen="+Screen.width+"x"+Screen.height+" dpi="+Screen.dpi);
            Application.Quit(0);
        } catch(Exception error) {Debug.LogError("CREATOR_COMMONJS_COVERAGE_FAIL "+error);Application.Quit(1);}
    }
}
