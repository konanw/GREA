using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

/// <summary>
/// The pages of a small self-made fruit stall. Shop, Bag and Mail fit every screen. The other four hold one kind of
/// defect each, and most of them show on one screen only.
/// </summary>
public sealed class StallGame : MonoBehaviour
{
    static readonly Color Paper = new Color(0.93f, 0.89f, 0.78f), Ink = new Color(0.2f, 0.16f, 0.12f),
        Leaf = new Color(0.36f, 0.6f, 0.4f), Shade = new Color(0, 0, 0, 0.6f), Clear = new Color(0, 0, 0, 0);

    Font font;
    RectTransform canvas;
    GameObject open;

    void Start()
    {
        font = Font.CreateDynamicFontFromOSFont(new[] { "PingFang SC", "Heiti SC", "Arial" }, 32);
        FindFirstObjectByType<Camera>().backgroundColor = new Color(0.1f, 0.2f, 0.5f);
        new GameObject("EventSystem", typeof(EventSystem), typeof(StandaloneInputModule));
        var host = new GameObject("Stall", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
        host.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
        var scaler = host.GetComponent<CanvasScaler>();
        scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
        scaler.referenceResolution = new Vector2(750, 1334);
        scaler.screenMatchMode = CanvasScaler.ScreenMatchMode.Expand;
        canvas = (RectTransform)host.transform;
        Show("Shop");
    }

    void Show(string page)
    {
        if (open != null)
            Destroy(open);
        var root = Node(page, canvas, Vector2.zero, Vector2.one, Vector2.zero, Vector2.zero);
        open = root.gameObject;
        if (page != "Gaps")
            Picture("Back", root, Vector2.zero, Vector2.one, Vector2.zero, Vector2.zero, Paper).raycastTarget = false;
        var safe = Node("Safe", root, Vector2.zero, Vector2.one, Vector2.zero, Vector2.zero);
        safe.gameObject.AddComponent<InsideSafeArea>();
        switch (page)
        {
            case "Shop": Shop(safe); break;
            case "Bag": Bag(safe); break;
            case "Mail": Mail(root, safe); break;
            case "Notch": Notch(root); break;
            case "Words": Words(safe); break;
            case "Gaps": Gaps(root); break;
            case "Taps": Taps(safe); break;
        }
    }

    // ---------- pages that fit ----------

    void Shop(RectTransform safe)
    {
        Title(safe, "水果摊");
        var names = new[] { "Bag", "Mail", "Notch", "Words", "Gaps", "Taps" };
        for (int index = 0; index < names.Length; index++)
        {
            var name = names[index];
            Button("Open" + name, safe, name, new Vector2(0.5f, 0.5f), new Vector2(0, 260 - index * 110), new Vector2(360, 88), () => Show(name));
        }
        // A bar whose picture and buttons go down to the edge on purpose, with the words kept inside the safe area.
        var root = (RectTransform)safe.parent;
        var bar = Picture("Bar", root, Vector2.zero, new Vector2(1, 0), Vector2.zero, new Vector2(0, 170), Leaf).rectTransform;
        for (int index = 0; index < 3; index++)
        {
            var tab = Picture("Tab" + index, bar, new Vector2(index / 3f, 0), new Vector2((index + 1) / 3f, 1), Vector2.zero, Vector2.zero, Leaf);
            tab.gameObject.AddComponent<Button>();
            Label("Word", tab.rectTransform, new[] { "摊位", "仓库", "好友" }[index], 30, new Vector2(0, 1), Vector2.one, new Vector2(0, -80), Vector2.zero);
        }
    }

    void Bag(RectTransform safe)
    {
        Title(safe, "仓库");
        Button("Back", safe, "返回", new Vector2(0, 1), new Vector2(90, -60), new Vector2(140, 72), () => Show("Shop"));
        var view = Node("List", safe, Vector2.zero, Vector2.one, new Vector2(40, 40), new Vector2(-40, -140));
        view.gameObject.AddComponent<RectMask2D>();
        view.gameObject.AddComponent<Image>().color = new Color(1, 1, 1, 0.2f); // the rows it cuts do not overflow it
        var scroll = view.gameObject.AddComponent<ScrollRect>();
        var rows = Node("Rows", view, new Vector2(0, 1), Vector2.one, new Vector2(0, -2400), Vector2.zero);
        (scroll.content, scroll.viewport, scroll.horizontal) = (rows, view, false);
        for (int index = 0; index < 20; index++) // most of them are scrolled out, and one is cut by the edge of the list
        {
            var row = Picture("Row" + index, rows, new Vector2(0, 1), Vector2.one, new Vector2(0, -index * 120 - 110), new Vector2(0, -index * 120), Color.white).rectTransform;
            Label("Name", row, $"<b>苹果</b> {index + 1} 筐", 32, Vector2.zero, new Vector2(0.6f, 1), new Vector2(24, 0), Vector2.zero, TextAnchor.MiddleLeft);
            Button("Sell", row, "卖出", new Vector2(1, 0.5f), new Vector2(-100, 0), new Vector2(160, 72), () => { });
        }
        // A caption stands below its picture, outside of it.
        var basket = Picture("Basket", safe, Vector2.one, Vector2.one, new Vector2(-130, -80), new Vector2(-50, -20), Leaf).rectTransform;
        Label("Caption", basket, "共二十筐", 24, new Vector2(0.5f, 0), new Vector2(0.5f, 0), new Vector2(-80, -36), new Vector2(80, -4));
        // A badge lies across the border of its picture.
        Label("Badge", basket, "新", 24, new Vector2(1, 1), new Vector2(1, 1), new Vector2(-30, -22), new Vector2(14, 14));
    }

    // A window over the page behind it: the words of that page show through the shade.
    void Mail(RectTransform root, RectTransform safe)
    {
        Shop(safe);
        var shade = Picture("Shade", root, Vector2.zero, Vector2.one, Vector2.zero, Vector2.zero, Shade);
        shade.gameObject.AddComponent<Button>().onClick.AddListener(() => Show("Shop")); // a tap beside the window closes it
        var window = Picture("Window", root, new Vector2(0.5f, 0.5f), new Vector2(0.5f, 0.5f), new Vector2(-300, -380), new Vector2(300, 380), Color.white).rectTransform;
        Label("Heading", window, "信件", 40, new Vector2(0, 1), Vector2.one, new Vector2(0, -100), Vector2.zero);
        Label("Letter", window, "今天的橘子很甜，送你两个。谢谢你昨天帮忙看摊，明天我会早一点来。", 30, Vector2.zero, Vector2.one, new Vector2(40, 160), new Vector2(-40, -120), TextAnchor.UpperLeft);
        Button("Take", window, "收下", new Vector2(0.5f, 0), new Vector2(0, 90), new Vector2(240, 88), () => Show("Shop"));
    }

    // ---------- pages with a defect ----------

    // Pinned to the screen instead of the safe area: under the notch, and only there.
    void Notch(RectTransform root)
    {
        Label("HighTitle", root, "今日特价", 40, new Vector2(0, 1), Vector2.one, new Vector2(0, -80), new Vector2(0, -16));
        Button("HighBack", root, "返回", new Vector2(0, 1), new Vector2(100, -50), new Vector2(140, 72), () => Show("Shop"));
    }

    void Words(RectTransform safe)
    {
        Title(safe, "称重");
        Button("Back", safe, "返回", new Vector2(0, 1), new Vector2(90, -60), new Vector2(140, 72), () => Show("Shop"));
        // One hangs from the left and one from the right edge; only a wide screen has room for both.
        Label("Weight", safe, "这一筐一共三十二斤半左右", 40, new Vector2(0, 0.6f), new Vector2(0, 0.6f), new Vector2(20, -30), new Vector2(540, 30), TextAnchor.MiddleLeft);
        Label("Price", safe, "每斤八元六角整", 40, new Vector2(1, 0.6f), new Vector2(1, 0.6f), new Vector2(-440, -30), new Vector2(-20, 30), TextAnchor.MiddleRight);
        // Too long for its button, and too long for its box.
        Button("Long", safe, "全部卖给隔壁的果汁铺子", new Vector2(0.5f, 0.4f), Vector2.zero, new Vector2(200, 80), () => { });
        var note = Label("Note", safe, "雨天路滑，请慢慢走。装筐以前先挑出碰伤的，轻拿轻放，码得整齐一些，卖相会更好。", 32,
            new Vector2(0.5f, 0.25f), new Vector2(0.5f, 0.25f), new Vector2(-200, -30), new Vector2(200, 30));
        note.verticalOverflow = VerticalWrapMode.Truncate;
    }

    // The background follows the safe area and keeps the width it was drawn for.
    void Gaps(RectTransform root)
    {
        var back = Picture("ShortBack", root, new Vector2(0.5f, 0), new Vector2(0.5f, 1), new Vector2(-375, 0), new Vector2(375, 0), Paper);
        back.gameObject.AddComponent<InsideSafeArea>().onlyHeight = true;
        Label("Title", back.rectTransform, "果园", 44, new Vector2(0, 1), Vector2.one, new Vector2(0, -110), new Vector2(0, -20));
        Button("Back", back.rectTransform, "返回", new Vector2(0, 1), new Vector2(90, -60), new Vector2(140, 72), () => Show("Shop"));
        // The background reaches the edge, but another colour begins where the bar at the bottom ends.
        var low = Picture("LowBack", root, Vector2.zero, new Vector2(1, 0), Vector2.zero, new Vector2(0, 0), Leaf);
        low.gameObject.AddComponent<BelowSafeArea>();
    }

    void Taps(RectTransform safe)
    {
        Title(safe, "过秤");
        Button("Back", safe, "返回", new Vector2(0, 1), new Vector2(90, -60), new Vector2(140, 72), () => Show("Shop"));
        Button("Covered", safe, "上秤", new Vector2(0.5f, 0.6f), Vector2.zero, new Vector2(240, 88), () => { });
        Picture("Glass", safe, new Vector2(0.5f, 0.6f), new Vector2(0.5f, 0.6f), new Vector2(-150, -60), new Vector2(150, 60), Clear);
        Button("Tiny", safe, "", new Vector2(0.5f, 0.45f), Vector2.zero, new Vector2(26, 26), () => { });
        // Placed by a distance from the top that only a long screen has.
        Button("Low", safe, "收摊", new Vector2(0.5f, 1), new Vector2(0, -1420), new Vector2(240, 88), () => { });
    }

    // ---------- parts ----------

    void Title(RectTransform safe, string words) =>
        Label("Title", safe, words, 44, new Vector2(0, 1), Vector2.one, new Vector2(180, -110), new Vector2(-180, -20));

    RectTransform Node(string name, RectTransform parent, Vector2 low, Vector2 high, Vector2 from, Vector2 to)
    {
        var node = (RectTransform)new GameObject(name, typeof(RectTransform)).transform;
        node.SetParent(parent, false);
        (node.anchorMin, node.anchorMax, node.offsetMin, node.offsetMax) = (low, high, from, to);
        return node;
    }

    Image Picture(string name, RectTransform parent, Vector2 low, Vector2 high, Vector2 from, Vector2 to, Color color)
    {
        var picture = Node(name, parent, low, high, from, to).gameObject.AddComponent<Image>();
        picture.color = color;
        return picture;
    }

    Text Label(string name, RectTransform parent, string words, int size, Vector2 low, Vector2 high, Vector2 from, Vector2 to,
        TextAnchor anchor = TextAnchor.MiddleCenter)
    {
        var label = Node(name, parent, low, high, from, to).gameObject.AddComponent<Text>();
        (label.font, label.fontSize, label.text, label.color, label.alignment, label.raycastTarget) = (font, size, words, Ink, anchor, false);
        label.verticalOverflow = VerticalWrapMode.Overflow;
        return label;
    }

    void Button(string name, RectTransform parent, string words, Vector2 anchor, Vector2 at, Vector2 size, UnityEngine.Events.UnityAction act)
    {
        var picture = Picture(name, parent, anchor, anchor, at - size / 2, at + size / 2, Leaf);
        picture.gameObject.AddComponent<Button>().onClick.AddListener(act);
        if (words.Length > 0)
            Label("Word", picture.rectTransform, words, 30, Vector2.zero, Vector2.one, Vector2.zero, Vector2.zero).horizontalOverflow = HorizontalWrapMode.Overflow;
    }
}

/// <summary>Keeps a node inside Screen.safeArea, also when the screen changes.</summary>
public sealed class InsideSafeArea : MonoBehaviour
{
    public bool onlyHeight;

    void Update()
    {
        var (node, safe) = ((RectTransform)transform, Screen.safeArea);
        node.anchorMin = new Vector2(onlyHeight ? node.anchorMin.x : safe.xMin / Screen.width, safe.yMin / Screen.height);
        node.anchorMax = new Vector2(onlyHeight ? node.anchorMax.x : safe.xMax / Screen.width, safe.yMax / Screen.height);
    }
}

/// <summary>Fills what lies below the safe area.</summary>
public sealed class BelowSafeArea : MonoBehaviour
{
    void Update() => ((RectTransform)transform).anchorMax = new Vector2(1, Screen.safeArea.yMin / Screen.height);
}
