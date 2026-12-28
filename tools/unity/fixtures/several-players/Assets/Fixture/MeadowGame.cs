using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Sockets;
using System.Text.RegularExpressions;
using System.Threading;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

/// <summary>
/// A small self-made game for several players: a meadow where everybody sees who else is there, can wave, and can push a
/// stone with the others. "断线" loses the connection, as a dead network does.
/// </summary>
public sealed class MeadowGame : MonoBehaviour
{
    public const string Own = "Mia";
    static readonly Color Grass = new Color(0.55f, 0.75f, 0.45f), Wood = new Color(0.5f, 0.35f, 0.25f), Paper = new Color(0.95f, 0.92f, 0.82f);

    public static MeadowGame Now;
    public bool IsIn;
    public Dictionary<string, double> Body = new Dictionary<string, double>();
    public event System.Action Pushed, Lost, Returned;
    public event System.Action<string, string> StoneFell;

    readonly ConcurrentQueue<string> inbox = new ConcurrentQueue<string>();
    TcpClient client;
    StreamWriter line;
    bool isReturning;
    Font font;
    RectTransform meadow, figures;
    Text news;

    void Start()
    {
        Now = this;
        font = Font.CreateDynamicFontFromOSFont(new[] { "PingFang SC", "Heiti SC", "Arial" }, 32);
        new GameObject("EventSystem", typeof(EventSystem), typeof(StandaloneInputModule));
        var host = new GameObject("Meadow", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
        host.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
        var scaler = host.GetComponent<CanvasScaler>();
        (scaler.uiScaleMode, scaler.referenceResolution) = (CanvasScaler.ScaleMode.ScaleWithScreenSize, new Vector2(750, 1334));
        meadow = (RectTransform)host.transform;
        Picture("Grass", meadow, Vector2.zero, new Vector2(1600, 2600), Grass);
        Button("Enter", "进场", new Vector2(0, -500), Enter);
    }

    void Enter()
    {
        Destroy(GameObject.Find("Enter"));
        figures = new GameObject("People", typeof(RectTransform)).GetComponent<RectTransform>();
        figures.SetParent(meadow, false);
        news = Label("News", meadow, "", 34, new Vector2(0, 480), new Vector2(700, 160));
        Label("Word", Picture("Stone", meadow, new Vector2(0, -250), new Vector2(180, 140), Wood), "石头", 32, Vector2.zero, new Vector2(180, 140));
        Button("Wave", "招手", new Vector2(-230, -500), () => line.WriteLine("{\"op\":\"wave\"}"));
        Button("Push", "推石头", new Vector2(0, -500), () =>
        {
            line.WriteLine("{\"op\":\"push\"}");
            Pushed?.Invoke();
        });
        Button("Drop", "断线", new Vector2(230, -500), Drop);
        Connect();
        IsIn = true;
    }

    void Drop()
    {
        Lost?.Invoke();
        client.Close();
        Destroy(GameObject.Find("Drop"));
        Button("Return", "重连", new Vector2(230, -500), () =>
        {
            Destroy(GameObject.Find("Return"));
            isReturning = true;
            Connect();
        });
    }

    void Connect()
    {
        var address = Regex.Match(System.Environment.GetEnvironmentVariable("MEADOW_READY") ?? "", "\"address\": *\"([^:]+):(\\d+)\"");
        client = new TcpClient(address.Groups[1].Value, int.Parse(address.Groups[2].Value));
        line = new StreamWriter(client.GetStream()) { AutoFlush = true, NewLine = "\n" };
        var reader = new StreamReader(client.GetStream());
        new Thread(() =>
        {
            try
            {
                for (string text; (text = reader.ReadLine()) != null;)
                    inbox.Enqueue(text);
            }
            catch (System.Exception error) when (error is IOException || error is System.ObjectDisposedException) { }
        }) { IsBackground = true }.Start();
        line.WriteLine($"{{\"op\":\"enter\",\"name\":\"{Own}\"}}");
    }

    void Update()
    {
        while (inbox.TryDequeue(out var text))
        {
            var names = Regex.Matches(text, "\"([A-Z][a-z]+)\"").Cast<Match>().Select(match => match.Groups[1].Value).ToList();
            if (text.Contains("\"people\""))
                Show(names);
            else if (text.Contains("\"you\""))
            {
                foreach (Match value in Regex.Matches(text, "\"(x|health)\": *([\\d.]+)"))
                    Body[value.Groups[1].Value] = double.Parse(value.Groups[2].Value, System.Globalization.CultureInfo.InvariantCulture);
                if (isReturning)
                    Returned?.Invoke();
                isReturning = false;
            }
            else if (text.Contains("\"fell\""))
            {
                Destroy(GameObject.Find("Stone"));
                news.text = "石头推开了，归 " + names[0];
                StoneFell?.Invoke(Regex.Match(text, "stone-\\d+").Value, news.text.Split(' ').Last());
            }
            else if (names[0] != Own)
                news.text += names[0] + " 向你招手\n";
        }
    }

    void Show(List<string> names)
    {
        foreach (Transform figure in figures)
            Destroy(figure.gameObject);
        for (int index = 0; index <= names.Count; index++)
        {
            var name = index == 0 ? Own : names[index - 1];
            var body = Picture("Player" + name, figures, new Vector2(-240 + 240 * index, index == 0 ? -60 : 80), new Vector2(110, 150), index == 0 ? Wood : Paper);
            Label("Name", body, name, 32, new Vector2(0, 100), new Vector2(220, 44));
        }
    }

    // ---------- parts ----------

    RectTransform Picture(string name, RectTransform parent, Vector2 at, Vector2 size, Color color)
    {
        var image = new GameObject(name, typeof(RectTransform), typeof(Image)).GetComponent<Image>();
        image.color = color;
        image.rectTransform.SetParent(parent, false);
        (image.rectTransform.anchoredPosition, image.rectTransform.sizeDelta) = (at, size);
        return image.rectTransform;
    }

    Text Label(string name, RectTransform parent, string words, int size, Vector2 at, Vector2 room)
    {
        var label = new GameObject(name, typeof(RectTransform), typeof(Text)).GetComponent<Text>();
        label.rectTransform.SetParent(parent, false);
        (label.rectTransform.anchoredPosition, label.rectTransform.sizeDelta) = (at, room);
        (label.font, label.fontSize, label.text, label.color, label.alignment, label.raycastTarget) = (font, size, words, Color.black, TextAnchor.MiddleCenter, false);
        return label;
    }

    void Button(string name, string words, Vector2 at, UnityEngine.Events.UnityAction act)
    {
        var plate = Picture(name, meadow, at, new Vector2(210, 110), Paper);
        plate.gameObject.AddComponent<Button>().onClick.AddListener(act);
        Label("Word", plate, words, 40, Vector2.zero, new Vector2(210, 110));
    }
}
