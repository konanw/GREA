# 3. Add a window

English | [简体中文](../../教程/03-加一个窗口.md)

In this chapter the main screen gets a Journal button. It opens a window that says how often you sailed, how many levels you won and how many stars you have.

![The Journal button on the main screen, and the open journal](../../images/tutorial/journal.jpg)

A window consists of four things: a name, a script, a Prefab and its texts. If one is missing, the console says which when you press the button.

## 1. The name

Open `Assets/Game/Scripts/Presentation/FerryWindow.cs` and change two places. First add `Journal` at the end of `WindowName`:

```csharp
public enum WindowName { Home = 1, Battle, Map, Prepare, Crew, Dock, Tasks, Signin, Codex, Shop, Settings, Boon, Pause, Settle, Reward, Idle, Privacy, Revive, Channel, Cloud, Conflict, Rank, Journal }
```

Then say in `Register` how it appears. It joins the line of the settings and the codex, which means: a dark shade behind it, a tap outside closes it, and only one such window is open at a time.

```csharp
foreach (var id in new[] { WindowName.Prepare, WindowName.Tasks, WindowName.Signin, WindowName.Codex, WindowName.Shop, WindowName.Settings, WindowName.Journal }) Add(id, WindowViewType.Single, .72, true);
```

## 2. The script

Create `Assets/Game/Scripts/Presentation/Windows/JournalWindow.cs`:

```csharp
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // How far the player has come.
    public sealed class JournalWindow : FerryWindow
    {
        public Text text; public Button ok;

        protected override void Build() => Bind(ok, Close);

        protected override void Refresh()
        {
            var state = App.Session.State;
            text.text = App.T("journal.text", state.battles, state.LevelsWon, state.StarsTotal);
        }
    }
}
```

`Build` runs only the first time the window opens; connect the buttons there. `Refresh` runs each time it opens, whenever the account changes and when the language changes; fill in the content there. Buttons and fields are ordinary Unity references. Nothing is looked up by name.

## 3. The button on the main screen

Open `HomeWindow.cs` in the same folder and add `journal` at the end of the buttons:

```csharp
public Purse purse; public Image logo; public Button sail, map, crew, dock, shop, endless, tasks, signin, codex, settings, idle, cloud, journal;
```

Connect it in `Build`, right after the cloud button:

```csharp
Bind(cloud, () => App.Open(WindowName.Cloud)); Bind(journal, () => App.Open(WindowName.Journal));
```

## 4. The texts

Texts are not written in code. In `Assets/Game/Content/Labels/zh.json`, add four lines after the one with `"home.sail"`:

```json
 "journal.title": "航海日志",
 "journal.short": "日志",
 "journal.text": "出航 {0} 次\n通过 {1} 关\n拿到 {2} 颗星",
 "journal.take": "收下登船礼",
```

At the same place in `en.json`:

```json
 "journal.title": "Journal",
 "journal.short": "Journal",
 "journal.text": "Crossings: {0}\nLevels won: {1}\nStars: {2}",
 "journal.take": "Take the gift",
```

`{0}` to `{2}` are the three numbers from the script. The last line is for the next chapter.

The game's font contains only the Chinese characters the game uses, which keeps the file small. The ones above are included. If you use a new one later, a test in the editor reminds you to make the font again.

## 5. The Prefab

You can make it by hand: copy `IdleWindow.prefab`, replace the script, delete what you do not need and drag the references into place. Or let a script do it, with the same result and nothing forgotten. Create `Assets/Game/Editor/MakeJournal.cs`:

```csharp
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
```

Go back to Unity, wait until it has compiled, and choose **Ferry > Make the journal window** once. It turns a copy of the window for idle income into the journal, and a copy of the Codex button into the Journal button. After that the script has done its work and can be deleted.

## See it

Press Play. There is a Journal button with a cup on the left of the main screen. Open it; the numbers should match what you played. Finish another battle and look again: the numbers changed, although you wrote no code to update them. Every open window hears about a change of the account.

Switch the language in the settings, and the texts of the window change too.

The order of windows, going back and releasing them are the work of `WindowNavigator` in the framework package; see [its description](../../../tools/unity/framework/packages/com.grea.framework/README.md) (Chinese).

Next: [Save progress](04-save-progress.md).
