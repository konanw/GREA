using Ferry.Presentation;
using UnityEditor;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.EditorTools
{
    // Makes the journal window out of the window for idle income, and its button on the main screen out of the one for the codex.
    static class MakeJournal
    {
        const string Windows = "Assets/Game/Content/Prefabs/Windows/", Icons = "Assets/Game/Content/Images/Icons/";

        [MenuItem("Ferry/Make the journal window")]
        static void Make()
        {
            AssetDatabase.CopyAsset(Windows + "IdleWindow.prefab", Windows + "JournalWindow.prefab");
            using (var edit = new PrefabUtility.EditPrefabContentsScope(Windows + "JournalWindow.prefab"))
            {
                var root = edit.prefabContentsRoot;
                var old = root.GetComponent<IdleWindow>();
                var body = old.body;
                Object.DestroyImmediate(old);
                foreach (var name in new[] { "Coin", "Coins", "PartsIcon", "Parts", "Full", "Actions/DoubleButton" }) Object.DestroyImmediate(body.Find(name).gameObject);

                var window = root.AddComponent<JournalWindow>();
                window.body = body;
                window.text = body.Find("Text").GetComponent<Text>();
                window.ok = body.Find("Actions/TakeButton").GetComponent<Button>();
                window.ok.name = "OkButton";
                window.text.rectTransform.sizeDelta = new Vector2(560, 130);
                window.text.rectTransform.anchoredPosition = new Vector2(0, -420);
                body.Find("Chest").GetComponent<Image>().sprite = Icon("trophy");
                body.Find("Title/Text").GetComponent<UiLabel>().key = "journal.title";
                window.ok.GetComponentInChildren<UiLabel>().key = "common.close";
            }
            using (var edit = new PrefabUtility.EditPrefabContentsScope(Windows + "HomeWindow.prefab"))
            {
                var home = edit.prefabContentsRoot.GetComponent<HomeWindow>();
                home.journal = Object.Instantiate(home.codex, home.codex.transform.parent);
                home.journal.name = "JournalButton";
                var place = (RectTransform)home.journal.transform;
                place.anchorMin = place.anchorMax = new Vector2(0, .5f);
                place.anchoredPosition = new Vector2(62, -40);
                place.Find("Icon").GetComponent<Image>().sprite = Icon("trophy");
                place.Find("Label").GetComponent<UiLabel>().key = "journal.short";
            }
            ContentIndexer.Refresh();
        }

        static Sprite Icon(string name) => AssetDatabase.LoadAssetAtPath<Sprite>(Icons + name + ".png");
    }
}
