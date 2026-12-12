using System;
using System.Collections;
using UnityEngine;
using V = @@VALUE@@;

public sealed class CreatorPrefabRootNamePlayer : MonoBehaviour
{
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void Begin() { new GameObject("source prefab name test").AddComponent<CreatorPrefabRootNamePlayer>(); }

    IEnumerator Start()
    {
        yield return null;
        try {
            object prefab = Grea.CreatorAssetPackages.SerializedAsset("main", @@UUID@@);
            if (V.IsNullish(prefab)) throw new Exception("Source Prefab was not loaded");
            object cc = V.GlobalValue("cc");
            object first = V.InvokeMember(cc, "instantiate", new object[] {prefab});
            string firstName = V.ToStringValue((object)V.Index(first, "name"));
            object parent = Grea.SourceEngineNodes.BindNode(new GameObject("c2"));
            V.InvokeMember(parent, "addChild", new object[] {first});
            object found = V.InvokeMember(parent, "getChildByPath", new object[] {@@EXPECTED@@});
            if (!V.StrictEqual(found, first)) throw new Exception("Source child path did not resolve the Prefab clone");
            object data = V.Index(prefab, "data");
            string dataName = V.ToStringValue((object)V.Index(data, "name"));
            V.WriteProperty(data, "name", "changed-source-root");
            object second = V.InvokeMember(cc, "instantiate", new object[] {prefab});
            string changedName = V.ToStringValue((object)V.Index(second, "name"));
            Debug.Log("CREATOR_PREFAB_ROOT_NAMES first=" + firstName + " data=" + dataName + " changed=" + changedName);
            if (firstName != @@EXPECTED@@ || dataName != @@EXPECTED@@ || changedName != "changed-source-root")
                throw new Exception("Source Prefab root naming differs");
            Debug.Log("CREATOR_PREFAB_ROOT_NAME_PASS screen=" + Screen.width + "x" + Screen.height + " dpi=" + Screen.dpi);
            Application.Quit(0);
        } catch (Exception error) { Debug.LogError("CREATOR_PREFAB_ROOT_NAME_FAIL " + error); Application.Quit(1); }
    }
}
