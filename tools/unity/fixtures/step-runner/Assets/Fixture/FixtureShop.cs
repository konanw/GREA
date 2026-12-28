using System.Collections;
using GreaDevelopment.Steps;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

// Test fixture: a main window, a scrolling shop with a confirm popup and a delayed sold-out state.
public sealed class FixtureShop : MonoBehaviour
{
    Font font;
    GameObject main, shop, popup, settle;
    Text status, slipped;
    int pending = -1;

    void Awake()
    {
        font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
        var system = new GameObject("EventSystem", typeof(EventSystem), typeof(StandaloneInputModule));
        var canvasObject = new GameObject("Canvas", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
        canvasObject.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
        var scaler = canvasObject.GetComponent<CanvasScaler>();
        scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
        scaler.referenceResolution = new Vector2(750, 1334); scaler.matchWidthOrHeight = 1f;
        var canvas = canvasObject.transform;

        main = Panel(canvas, "MainWindow", new Color(0.2f, 0.2f, 0.3f));
        Button(main.transform, "ShopButton", "商店", new Vector2(0, 0), () => { shop.SetActive(true); });

        // Slides away under the first press, so uGUI delivers no click; the second press works.
        Button(main.transform, "SlipButton", "滑动", new Vector2(0, -400), () => slipped.text = "已点中");
        slipped = Label(main.transform, "SlipStatus", "未点中", new Vector2(0, -500), new Vector2(300, 60));
        main.transform.Find("SlipButton").gameObject.AddComponent<SlipOnce>();

        // The settlement comes up long after the click, later than a step waits by default.
        Button(main.transform, "BattleButton", "开战", new Vector2(0, 400), () => StartCoroutine(SettleLater()));

        shop = Panel(canvas, "ShopWindow", new Color(0.3f, 0.25f, 0.2f));
        Button(shop.transform, "CloseButton", "关闭", new Vector2(250, 600), () => shop.SetActive(false));
        status = Label(shop.transform, "Status", "", new Vector2(0, 520), new Vector2(700, 60));
        status.gameObject.SetActive(false);
        var input = new GameObject("SearchField", typeof(RectTransform), typeof(Image), typeof(InputField));
        Place(input.transform, shop.transform, new Vector2(-150, 430), new Vector2(400, 70));
        var field = input.GetComponent<InputField>();
        field.textComponent = Label(input.transform, "Text", "", Vector2.zero, new Vector2(380, 60));
        field.textComponent.color = Color.black;
        var toggleObject = new GameObject("AutoToggle", typeof(RectTransform), typeof(Image), typeof(Toggle));
        Place(toggleObject.transform, shop.transform, new Vector2(200, 430), new Vector2(70, 70));
        var toggle = toggleObject.GetComponent<Toggle>();
        toggle.targetGraphic = toggleObject.GetComponent<Image>();
        toggle.isOn = false;

        var scrollObject = new GameObject("GoodsList", typeof(RectTransform), typeof(Image), typeof(ScrollRect));
        Place(scrollObject.transform, shop.transform, new Vector2(0, -150), new Vector2(700, 1000));
        var viewport = new GameObject("Viewport", typeof(RectTransform), typeof(Image), typeof(RectMask2D));
        Place(viewport.transform, scrollObject.transform, Vector2.zero, new Vector2(700, 1000));
        viewport.GetComponent<Image>().color = new Color(0, 0, 0, 0.2f);
        var content = new GameObject("Content", typeof(RectTransform), typeof(VerticalLayoutGroup), typeof(ContentSizeFitter));
        var contentRect = (RectTransform)content.transform;
        contentRect.SetParent(viewport.transform, false);
        contentRect.anchorMin = new Vector2(0, 1); contentRect.anchorMax = new Vector2(1, 1); contentRect.pivot = new Vector2(0.5f, 1);
        content.GetComponent<ContentSizeFitter>().verticalFit = ContentSizeFitter.FitMode.PreferredSize;
        var layout = content.GetComponent<VerticalLayoutGroup>();
        layout.spacing = 10; layout.childControlHeight = false; layout.childControlWidth = false; layout.childForceExpandHeight = false;
        var scroll = scrollObject.GetComponent<ScrollRect>();
        scroll.viewport = (RectTransform)viewport.transform; scroll.content = contentRect; scroll.horizontal = false;

        var template = new GameObject("GoodsItem", typeof(RectTransform), typeof(Image), typeof(LayoutElement));
        ((RectTransform)template.transform).sizeDelta = new Vector2(680, 120);
        template.GetComponent<Image>().color = new Color(0.9f, 0.9f, 0.8f);
        Label(template.transform, "Name", "", new Vector2(-180, 0), new Vector2(300, 80)).color = Color.black;
        var sold = Label(template.transform, "SoldOut", "已售罄", new Vector2(200, 0), new Vector2(200, 80));
        sold.color = Color.red;
        sold.gameObject.SetActive(false);
        for (int i = 1; i <= 20; i++)
        {
            var item = Instantiate(template, contentRect);
            item.transform.Find("Name").GetComponent<Text>().text = "礼包 " + i;
            int index = i;
            Button(item.transform, "BuyButton", "购买", new Vector2(200, 0), () => { pending = index; popup.SetActive(true); });
        }
        Destroy(template);

        popup = Panel(canvas, "ConfirmPopup", new Color(0, 0, 0, 0.7f));
        Button(popup.transform, "m_btnOk", "确定", Vector2.zero, () =>
        {
            popup.SetActive(false);
            GreaStepRunner.RecordMessage(true, "shop.buy", $"{{\"item\":{pending},\"count\":1}}");
            StartCoroutine(SellLater(contentRect, pending));
        });
        settle = Panel(canvas, "SettleWindow", new Color(0.25f, 0.35f, 0.25f));
        Button(settle.transform, "ContinueButton", "继续", Vector2.zero, () => settle.SetActive(false));
        shop.SetActive(false);
        popup.SetActive(false);
        settle.SetActive(false);
    }

    IEnumerator SettleLater()
    {
        yield return new WaitForSecondsRealtime(20f);
        settle.transform.SetAsLastSibling();
        settle.SetActive(true);
    }

    // The sold-out state appears after an animation-like delay, longer than a step's default wait.
    IEnumerator SellLater(Transform content, int index)
    {
        yield return new WaitForSecondsRealtime(1.25f);
        var item = content.GetChild(index - 1);
        item.Find("SoldOut").gameObject.SetActive(true);
        item.Find("BuyButton").gameObject.SetActive(false);
        status.text = "已售罄：礼包 " + index;
        status.gameObject.SetActive(true);
        GreaStepRunner.RecordMessage(false, "shop.sold", $"{{\"item\":{index}}}");
        GreaStepRunner.RecordState($"{{\"sold\":[{index}]}}");
    }

    GameObject Panel(Transform parent, string name, Color color)
    {
        var panel = new GameObject(name, typeof(RectTransform), typeof(Image));
        var rect = (RectTransform)panel.transform;
        rect.SetParent(parent, false);
        rect.anchorMin = Vector2.zero; rect.anchorMax = Vector2.one; rect.offsetMin = rect.offsetMax = Vector2.zero;
        panel.GetComponent<Image>().color = color;
        return panel;
    }

    static void Place(Transform node, Transform parent, Vector2 position, Vector2 size)
    {
        var rect = (RectTransform)node;
        rect.SetParent(parent, false);
        rect.anchoredPosition = position;
        rect.sizeDelta = size;
    }

    Text Label(Transform parent, string name, string value, Vector2 position, Vector2 size)
    {
        var node = new GameObject(name, typeof(RectTransform), typeof(Text));
        Place(node.transform, parent, position, size);
        var text = node.GetComponent<Text>();
        text.font = font; text.fontSize = 36; text.alignment = TextAnchor.MiddleCenter; text.text = value;
        text.raycastTarget = false;
        return text;
    }

    void Button(Transform parent, string name, string caption, Vector2 position, UnityEngine.Events.UnityAction click)
    {
        var node = new GameObject(name, typeof(RectTransform), typeof(Image), typeof(Button));
        Place(node.transform, parent, position, new Vector2(200, 90));
        node.GetComponent<Image>().color = new Color(0.4f, 0.7f, 0.4f);
        node.GetComponent<Button>().onClick.AddListener(click);
        Label(node.transform, "Label", caption, Vector2.zero, new Vector2(200, 90)).color = Color.black;
    }
}

sealed class SlipOnce : MonoBehaviour, IPointerDownHandler
{
    bool done;

    public void OnPointerDown(PointerEventData eventData)
    {
        if (done)
            return;
        done = true;
        StartCoroutine(Slide());
    }

    IEnumerator Slide()
    {
        var rect = (RectTransform)transform;
        var home = rect.anchoredPosition;
        rect.anchoredPosition = home + new Vector2(0, 250);
        yield return new WaitForSecondsRealtime(0.3f);
        rect.anchoredPosition = home;
    }
}
