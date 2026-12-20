// Plays the converted sample window and checks that it behaves: buttons, states, animations, lists and texts.
// Used by tests/recovery/test_fairygui_convert.py; started through InterfaceBehaviourStart.Run in batch mode.
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Game.Presentation;
using TMPro;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

public static class InterfaceBehaviourStart
{
    public static void Run()
    {
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene);
        EditorSettings.enterPlayModeOptionsEnabled = true;
        EditorSettings.enterPlayModeOptions = EnterPlayModeOptions.DisableDomainReload;
        EditorApplication.EnterPlaymode();
    }
}

public sealed class InterfaceBehaviour : MonoBehaviour
{
    readonly List<string> lines = new();

    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void Begin() => new GameObject("Check", typeof(EventSystem), typeof(InterfaceBehaviour));

    void Check(string name, bool passed, object seen = null) => lines.Add($"{(passed ? "ok" : "failed")}\t{name}\t{seen}");

    static Transform Find(Transform root, string name) => root.GetComponentsInChildren<Transform>(true).First(part => part.name == name);

    IEnumerator Start()
    {
        Application.runInBackground = true;
        Application.logMessageReceived += (message, _, type) =>
        {
            // The Editor's own search index complains in a project without a window.
            if (type == LogType.Exception && !message.Contains("ArgumentOutOfRange")) lines.Add("failed\texception\t" + message);
        };
        var canvas = new GameObject("Canvas", typeof(Canvas), typeof(GraphicRaycaster));
        canvas.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>("Assets/Game/Content/Prefabs/UI/Sample/MainWindow.prefab");
        var view = Instantiate(prefab, canvas.transform);
        var star = Find(view.transform, "Star");
        yield return new WaitForSeconds(0.15f);
        var middle = star.localScale.x;
        yield return new WaitForSeconds(0.8f);
        Check("the opening animation runs and ends", middle > 0 && middle != 1 && Mathf.Abs(star.localScale.x - 1) < 0.001f, middle);
        var motion = view.GetComponent<ViewMotion>();
        motion.Play("turn", -1);
        yield return new WaitForSeconds(0.5f);
        var turned = star.localEulerAngles.z;
        motion.Stop("turn");
        yield return new WaitForSeconds(0.1f);
        Check("an endless animation stops on request", turned > 10 && Mathf.Abs(star.localEulerAngles.z - turned) < 20, turned);

        var states = view.GetComponent<ViewStates>();
        var note = Find(view.transform, "Note").gameObject;
        var mark = (RectTransform)Find(view.transform, "Mark");
        Toggle first = Find(view.transform, "First").GetComponent<Toggle>(), second = Find(view.transform, "Second").GetComponent<Toggle>();
        Check("the first page is open", !note.activeSelf && first.isOn && !second.isOn);
        var pointer = new PointerEventData(EventSystem.current) { button = PointerEventData.InputButton.Left };
        ExecuteEvents.Execute(second.gameObject, pointer, ExecuteEvents.pointerClickHandler);
        yield return null;
        Check("a tab opens its page", states.PageName(0) == "second" && note.activeSelf && !first.isOn && mark.anchoredPosition.x == 310, mark.anchoredPosition);
        ExecuteEvents.Execute(second.gameObject, pointer, ExecuteEvents.pointerClickHandler);
        yield return null;
        Check("a chosen tab stays chosen", second.isOn && states.PageName(0) == "second");
        states.SetPage("tab", "first");
        yield return null;
        Check("code opens a page", first.isOn && !second.isOn && !note.activeSelf && mark.anchoredPosition.x == 240);

        var button = Find(view.transform, "Ok").gameObject;
        var lit = Find(button.transform, "Lit").gameObject;
        var clicks = 0;
        button.GetComponent<Button>().onClick.AddListener(() => clicks++);
        ExecuteEvents.Execute(button, pointer, ExecuteEvents.pointerDownHandler);
        yield return null;
        var pressed = Mathf.Abs(button.transform.localScale.x - 0.9f) < 0.001f && lit.activeSelf;
        ExecuteEvents.Execute(button, pointer, ExecuteEvents.pointerUpHandler);
        ExecuteEvents.Execute(button, pointer, ExecuteEvents.pointerClickHandler);
        yield return null;
        Check("a button shows that it is pressed", pressed && !lit.activeSelf && clicks == 1 && Mathf.Abs(button.transform.localScale.x - 1) < 0.001f, clicks);
        var hits = new List<RaycastResult>();
        pointer.position = RectTransformUtility.WorldToScreenPoint(null, button.transform.TransformPoint(((RectTransform)button.transform).rect.center));
        EventSystem.current.RaycastAll(pointer, hits);
        Check("a touch reaches the button", hits.Count > 0 && hits[0].gameObject == button, hits.Count);

        var list = view.GetComponentInChildren<ItemList>();
        list.SetCount(7, (index, row) => row.GetComponentInChildren<TMP_Text>(true).text = "row " + index);
        yield return null;
        yield return null;
        var height = list.Content.rect.height;
        list.SetCount(2);
        yield return null;
        yield return null;
        Check("a list grows and shrinks", Mathf.Abs(height - 304) < 0.5f && Mathf.Abs(list.Content.rect.height - 84) < 0.5f && list.Content.childCount == 7, height);
        var bar = Find(view.transform, "Life").GetComponent<Slider>();
        bar.value = 90;
        yield return null;
        Check("a bar writes its value", bar.GetComponentInChildren<TMP_Text>().text == "90/120", bar.GetComponentInChildren<TMP_Text>().text);
        var bubble = (RectTransform)Find(view.transform, "Bubble");
        var wide = bubble.rect.width;
        Find(bubble, "Words").GetComponent<TMP_Text>().text = "tiny";
        yield return null;
        yield return null;
        Check("a view follows its text", bubble.rect.width < wide - 50 && bubble.rect.width > 30, bubble.rect.width);
        var blink = Find(view.transform, "Blink").GetComponent<Image>();
        var frames = new HashSet<string>();
        for (var time = 0f; time < 0.7f; time += Time.deltaTime)
        {
            frames.Add(blink.sprite.name);
            yield return null;
        }
        Check("a frame animation shows every picture", frames.Count == 3, string.Join(",", frames));
        var input = view.GetComponentInChildren<TMP_InputField>();
        Check("an input shows its hint", input.characterLimit == 12 && input.placeholder.enabled && ((TMP_Text)input.placeholder).text == "type here");
        File.WriteAllText("Analysis/behaviour.txt", string.Join("\n", lines) + "\n");
        EditorApplication.Exit(0);
    }
}
