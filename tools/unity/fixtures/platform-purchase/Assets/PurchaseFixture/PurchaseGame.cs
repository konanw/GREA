using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Google.Protobuf.WellKnownTypes;
using Grea.Foundation.Runtime;
using Grea.Game.Contracts;
using Grea.Game.Platform;
using Grea.ServerClient;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;
using S = Grea.Server.V1;

// A game with one product, for the purchase scenarios: one window, a coin counter, a buy button and what became of the
// last purchase. The channel is always the simulated one. With GREA_SERVER_READY_JSON (the ready line of a local GREA
// server) orders and coins are the server's; without it SimulatedOrderBackend keeps the orders in the game's save.
public sealed class PurchaseGame : MonoBehaviour
{
    const string Sku = "coins.100";

    Text coins, status;
    Button buy;
    SimulatedPlatform platform;
    PurchaseFlow flow;
    KeyValueStore save;
    Func<Task<long>> readCoins;

    [Serializable]
    sealed class Ready { public string url = "", credentialFile = ""; }

    async void Start()
    {
        BuildWindow();
        try
        {
            var folder = Environment.GetEnvironmentVariable("PURCHASE_SAVE") ?? Application.persistentDataPath;
            var store = new FileSaveStore(folder, "player", "qa", true);
            try { store.Recover(); } catch (InvalidDataException) { }
            save = new KeyValueStore(store);

            // The composition root: the only place that knows which platform and which server the game runs on.
            platform = new SimulatedPlatform();
            PlatformSimulation.Use(platform);
            var ready = Environment.GetEnvironmentVariable("GREA_SERVER_READY_JSON");
            var orders = string.IsNullOrEmpty(ready) ? Alone() : await Connect(JsonUtility.FromJson<Ready>(ready));
            flow = new PurchaseFlow(platform, orders, new KeyValuePendingOrderStore(save), null,
                new PurchaseFlowOptions { QueryAttempts = 3, FirstRetryDelay = TimeSpan.FromSeconds(0.5), MaxRetryDelay = TimeSpan.FromSeconds(1) });

            await Refresh();
            await Resume();
            buy.interactable = true;
        }
        catch (Exception error)
        {
            Debug.LogException(error);
            status.text = "启动失败";
        }
    }

    IOrderBackend Alone()
    {
        var orders = new SimulatedOrderBackend(platform, save);
        orders.Granted += order => save.SetItem("coins", (Coins() + 100).ToString());
        readCoins = () => Task.FromResult(Coins());
        return orders;
    }

    long Coins() => long.Parse(save.GetItem("coins") ?? "0");

    async Task<IOrderBackend> Connect(Ready server)
    {
        var client = new GreaClient(server.url);
        var session = await client.SignInAsync("companion", File.ReadAllText(server.credentialFile).Trim());
        var player = session.PlayerId;
        if (string.IsNullOrEmpty(player))
        {
            // The first command creates the player.
            player = GreaClient.NewId();
            var created = await client.ExecuteAsync(player, new S.Command
            {
                OperationId = GreaClient.NewId(), Kind = "add", ExpectedRevision = 0, ConfigVersion = session.ConfigVersion,
                Payload = Any.Pack(new Int64Value()),
            });
            if (created.Outcome != S.Outcome.Committed) throw new InvalidOperationException("player not created: " + created.Code);
        }
        readCoins = async () => (await client.ReadAsync(player)).View.Unpack<Int64Value>().Value;
        return new ScriptedOrderBackend(platform, new GreaOrderBackend(client, () => player));
    }

    async Task Refresh()
    {
        // The counter shows what the server last said; offline it stays.
        if (platform.Online) coins.text = "金币 " + await readCoins();
    }

    async void Buy()
    {
        buy.interactable = false;
        status.text = "购买中";
        var outcome = await flow.BuyAsync(Sku);
        await Refresh();
        status.text = Describe(outcome);
        buy.interactable = true;
    }

    // At start and from the button, as a game does when it returns to the foreground. A paid order may still be on its
    // way to the game, so a pending answer is asked about a few more times.
    async Task Resume()
    {
        for (int attempt = 0; attempt < 10; attempt++)
        {
            var outcomes = await flow.ResumeAsync();
            await Refresh();
            status.text = outcomes.Count == 0 ? "没有待补订单" : "补单" + string.Join("、", outcomes.Select(Describe));
            if (!platform.Online || outcomes.All(o => o.State != PurchaseState.Pending)) return;
            await Task.Delay(1000);
        }
    }

    static string Describe(PurchaseOutcome outcome)
    {
        switch (outcome.State)
        {
            case PurchaseState.Granted: return "已到账";
            case PurchaseState.Canceled: return "已取消";
            case PurchaseState.Pending: return "待确认";
            default: return "失败 " + outcome.Error;
        }
    }

    void BuildWindow()
    {
        new GameObject("EventSystem", typeof(EventSystem), typeof(StandaloneInputModule));
        var canvas = new GameObject("Canvas", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
        canvas.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
        var scaler = canvas.GetComponent<CanvasScaler>();
        scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
        scaler.referenceResolution = new Vector2(750, 1334);
        scaler.matchWidthOrHeight = 1f;
        var window = Box(canvas.transform, "ShopWindow", Vector2.zero, new Vector2(700, 1200), new Color(0.2f, 0.22f, 0.3f));
        coins = Label(window, "Coins", "金币 -", new Vector2(0, 400));
        status = Label(window, "Status", "启动中", new Vector2(0, 250));
        buy = Click(window, "BuyButton", "购买", new Vector2(0, 0), Buy);
        buy.interactable = false;
        Click(window, "ResumeButton", "补单", new Vector2(0, -200), async () => await Resume());
    }

    static Transform Box(Transform parent, string name, Vector2 at, Vector2 size, Color color)
    {
        var box = new GameObject(name, typeof(RectTransform), typeof(Image));
        var rect = (RectTransform)box.transform;
        rect.SetParent(parent, false);
        rect.anchoredPosition = at;
        rect.sizeDelta = size;
        box.GetComponent<Image>().color = color;
        return rect;
    }

    static Button Click(Transform parent, string name, string text, Vector2 at, Action run)
    {
        var box = Box(parent, name, at, new Vector2(360, 130), new Color(0.25f, 0.55f, 0.35f));
        Label(box, "Text", text, Vector2.zero);
        var button = box.gameObject.AddComponent<Button>();
        button.onClick.AddListener(() => run());
        return button;
    }

    static Text Label(Transform parent, string name, string text, Vector2 at)
    {
        var label = new GameObject(name, typeof(RectTransform), typeof(Text)).GetComponent<Text>();
        var rect = label.rectTransform;
        rect.SetParent(parent, false);
        rect.anchoredPosition = at;
        rect.sizeDelta = new Vector2(640, 90);
        label.font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
        label.fontSize = 48;
        label.alignment = TextAnchor.MiddleCenter;
        label.text = text;
        label.raycastTarget = false;
        return label;
    }
}
