using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

// Test fixture: the first minutes of a small idle game. The hero fights by himself; a guide leads through signing in and
// two upgrades; red dots show what can be claimed. FIXTURE_FAULT puts one defect into it:
//   guide    the guide stops after the first claim, while the fight goes on;
//   covered  an invisible picture lies over the sign-in button;
//   claim    the game claims the sign-in reward by itself, as soon as its window opens or after three seconds;
//   popup    the notice comes back every time it closes;
//   source   the forge gives no gem although the item says so;
//   useless  the upgrade button takes the press and does nothing;
//   freeze   the fight stands still for a while and then goes on.
public sealed class NewcomerGame : MonoBehaviour
{
    /// <summary>What goes to the server; the test code listens.</summary>
    public static event Action<string> Sending;
    public static NewcomerGame Current { get; private set; }

    public readonly Dictionary<string, long> Bag = new Dictionary<string, long> { ["coin"] = 0, ["gem"] = 0 };
    public int Kills { get; private set; }
    public int Level { get; private set; } = 1;
    public int Step { get; private set; }
    public bool HasSigned { get; private set; }
    public bool GuideDone => Step >= 7;

    readonly List<GameObject> windows = new List<GameObject>();
    Font font;
    GameObject home, sign, forge, mall, notice, hand;
    Button signEntry, claim, signClose, forgeEntry, upgrade, forgeClose;
    Text state;
    string fault;

    void Awake()
    {
        Current = this;
        fault = Environment.GetEnvironmentVariable("FIXTURE_FAULT") ?? "";
        font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
        new GameObject("EventSystem", typeof(EventSystem), typeof(StandaloneInputModule));
        var canvasObject = new GameObject("Canvas", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
        canvasObject.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
        var scaler = canvasObject.GetComponent<CanvasScaler>();
        scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
        scaler.referenceResolution = new Vector2(750, 1334);
        scaler.matchWidthOrHeight = 1f;
        var canvas = canvasObject.transform;

        home = Panel(canvas, "HomeWindow", new Color(0.16f, 0.2f, 0.28f), Vector2.zero);
        state = Label(home.transform, "State", "", new Vector2(0, 520), new Vector2(700, 60));
        signEntry = MakeButton(home.transform, "SignEntry", "签到", new Vector2(-200, -450), () => Show(sign));
        forgeEntry = MakeButton(home.transform, "ForgeEntry", "锻造", new Vector2(200, -450), () => Show(forge));
        if (fault == "covered")
        {
            var cover = Panel(home.transform, "Cover", Color.clear, new Vector2(300, 200));
            ((RectTransform)cover.transform).anchoredPosition = new Vector2(-200, -450);
        }

        sign = Panel(canvas, "SignWindow", new Color(0.3f, 0.24f, 0.18f), new Vector2(600, 700));
        Label(sign.transform, "Title", "每日签到", new Vector2(0, 280), new Vector2(400, 60));
        claim = MakeButton(sign.transform, "ClaimButton", "领取", new Vector2(0, -100), Claim);
        signClose = MakeButton(sign.transform, "CloseButton", "关闭", new Vector2(0, -260), () => Hide(sign));

        forge = Panel(canvas, "ForgeWindow", new Color(0.2f, 0.3f, 0.22f), new Vector2(600, 700));
        Label(forge.transform, "Title", "锻造", new Vector2(0, 280), new Vector2(400, 60));
        upgrade = MakeButton(forge.transform, "UpgradeButton", "升级", new Vector2(0, -100), Upgrade);
        forgeClose = MakeButton(forge.transform, "CloseButton", "关闭", new Vector2(0, -260), () => Hide(forge));

        // The last goods lie below the view of the list, where a player has to drag to them.
        mall = Panel(canvas, "MallWindow", new Color(0.22f, 0.2f, 0.34f), new Vector2(600, 700));
        MakeButton(home.transform, "MallEntry", "商城", new Vector2(0, -560), () => Show(mall));
        MakeButton(mall.transform, "CloseButton", "关闭", new Vector2(0, -260), () => Hide(mall));
        var list = Panel(mall.transform, "GoodsList", new Color(0, 0, 0, 0.3f), new Vector2(500, 400));
        ((RectTransform)list.transform).anchoredPosition = new Vector2(0, 60);
        list.AddComponent<RectMask2D>();
        var content = Panel(list.transform, "Content", Color.clear, new Vector2(500, 1200));
        var top = (RectTransform)content.transform;
        top.anchorMin = top.anchorMax = top.pivot = new Vector2(0.5f, 1f);
        top.anchoredPosition = Vector2.zero;
        var scroll = list.AddComponent<ScrollRect>();
        (scroll.content, scroll.viewport, scroll.horizontal) = (top, (RectTransform)list.transform, false);
        for (var i = 1; i <= 10; i++)
        {
            var number = i;
            MakeButton(top, "Goods" + i, "免费宝石 " + i, new Vector2(0, 660 - 120 * i), () => TakeGoods(number)).image.color = new Color(0.6f, 0.6f, 0.85f);
        }

        notice = Panel(canvas, "NoticeWindow", new Color(0.35f, 0.3f, 0.12f), new Vector2(560, 300));
        ((RectTransform)notice.transform).anchoredPosition = new Vector2(0, 150);
        Label(notice.transform, "Title", "今日公告", new Vector2(0, 80), new Vector2(400, 60));
        MakeButton(notice.transform, "KnowButton", "知道了", new Vector2(0, -60), () => Hide(notice));

        hand = Panel(canvas, "GuideHand", new Color(1f, 0.85f, 0.2f, 0.9f), new Vector2(40, 40));
        hand.GetComponent<Image>().raycastTarget = false;
        foreach (var window in new[] { sign, forge, mall, notice })
            window.SetActive(false);
        windows.Add(home);
        ShowState();
    }

    IEnumerator Start()
    {
        Send("login");
        StartCoroutine(Fight());
        if (fault == "claim")
            StartCoroutine(ClaimAlone());
        yield return new WaitForSecondsRealtime(4f);
        // The notice closes by itself, so that a player who does nothing is not stopped by it.
        do
        {
            Show(notice);
            for (var left = 3f; left > 0f && notice.activeSelf; left -= Time.unscaledDeltaTime)
                yield return null;
            Hide(notice);
            yield return new WaitForSecondsRealtime(1.5f);
        } while (fault == "popup");
    }

    IEnumerator Fight()
    {
        while (true)
        {
            yield return new WaitForSecondsRealtime(fault == "freeze" && Kills == 8 ? 9f : 1f);
            Kills++;
            Send("heartbeat");
            ShowState();
        }
    }

    IEnumerator ClaimAlone()
    {
        for (var left = 3f; left > 0f && !sign.activeSelf; left -= Time.unscaledDeltaTime)
            yield return null;
        if (!HasSigned)
            Claim();
    }

    /// <summary>What the guide points at now, or null.</summary>
    public GameObject GuideTarget()
    {
        if (GuideDone || fault == "guide" && Step >= 2)
            return null;
        switch (Step)
        {
            case 0: return sign.activeSelf ? claim.gameObject : signEntry.gameObject;
            case 1: return claim.gameObject;
            case 2: return signClose.gameObject;
            case 3: return forgeEntry.gameObject;
            case 6: return forgeClose.gameObject;
            default: return upgrade.gameObject;
        }
    }

    public IEnumerable<GameObject> Dots()
    {
        if (!HasSigned)
            yield return sign.activeSelf ? claim.gameObject : signEntry.gameObject;
        if (Level < 3 && Bag["coin"] >= 10)
            yield return forge.activeSelf ? upgrade.gameObject : forgeEntry.gameObject;
    }

    public IEnumerable<GameObject> OpenWindows()
    {
        for (var i = windows.Count - 1; i > 0; i--)
            yield return windows[i];
    }

    void Update()
    {
        var target = GuideTarget();
        hand.SetActive(target != null);
        if (target == null)
            return;
        // On the button itself, so that the pictures show it in every viewport.
        hand.transform.SetParent(target.transform, false);
        ((RectTransform)hand.transform).anchoredPosition = new Vector2(80, -30);
    }

    void Send(string message) => Sending?.Invoke(message);

    void Claim()
    {
        Send("claim-sign");
        HasSigned = true;
        Bag["coin"] += 30;
        Bag["gem"] += 1;
        claim.interactable = false;
        Advance(1, 2);
        ShowState();
    }

    void Upgrade()
    {
        if (Bag["coin"] < 10 || fault == "useless")
            return;
        Send("upgrade");
        Bag["coin"] -= 10;
        Level++;
        if (fault != "source")
            Bag["gem"] += 1;
        Advance(4, 5);
        Advance(5, 6, Level >= 3);
        ShowState();
    }

    void TakeGoods(int number)
    {
        Send("take-goods");
        Bag["gem"] += number == 10 ? 1 : 0;
        ShowState();
    }

    void Show(GameObject window)
    {
        if (!windows.Contains(window))
            windows.Add(window);
        window.SetActive(true);
        window.transform.SetAsLastSibling();
        if (window == sign)
            Advance(0, 1);
        if (window == forge)
            Advance(3, 4);
    }

    void Hide(GameObject window)
    {
        windows.Remove(window);
        window.SetActive(false);
        if (window == sign)
            Advance(2, 3);
        if (window == forge)
            Advance(6, 7);
    }

    void Advance(int from, int to, bool when = true)
    {
        if (when && Step == from)
            Step = to;
    }

    void ShowState() => state.text = $"{Level} 级  击败 {Kills}  金币 {Bag["coin"]}  宝石 {Bag["gem"]}";

    static GameObject Panel(Transform parent, string name, Color color, Vector2 size)
    {
        var panel = new GameObject(name, typeof(RectTransform), typeof(Image));
        var rect = (RectTransform)panel.transform;
        rect.SetParent(parent, false);
        if (size == Vector2.zero)
        {
            rect.anchorMin = Vector2.zero;
            rect.anchorMax = Vector2.one;
        }
        rect.sizeDelta = size;
        panel.GetComponent<Image>().color = color;
        return panel;
    }

    Text Label(Transform parent, string name, string value, Vector2 position, Vector2 size)
    {
        var node = new GameObject(name, typeof(RectTransform), typeof(Text));
        var rect = (RectTransform)node.transform;
        rect.SetParent(parent, false);
        rect.anchoredPosition = position;
        rect.sizeDelta = size;
        var text = node.GetComponent<Text>();
        (text.font, text.fontSize, text.alignment, text.text, text.raycastTarget) = (font, 36, TextAnchor.MiddleCenter, value, false);
        return text;
    }

    Button MakeButton(Transform parent, string name, string caption, Vector2 position, UnityEngine.Events.UnityAction click)
    {
        var node = Panel(parent, name, new Color(0.45f, 0.75f, 0.45f), new Vector2(200, 90));
        ((RectTransform)node.transform).anchoredPosition = position;
        var button = node.AddComponent<Button>();
        button.onClick.AddListener(click);
        Label(node.transform, "Label", caption, Vector2.zero, new Vector2(200, 90)).color = Color.black;
        return button;
    }
}
