using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;

namespace Remake.EditorTools
{
    /// <summary>Builds ShopWindow.prefab, a variant of the converted window, and the scene that shows it.</summary>
    public static class ShopSetup
    {
        const string Converted = "Assets/Game/Content/Prefabs/Shop/Shop.prefab", Folder = "Assets/Shop/";

        // R1 and R2: names, amounts and prices are those written on the converted window.
        static readonly Offer[] Offers =
        {
            new Offer { id = "coins-100", price = 6, coins = 100 },
            new Offer { id = "gems-10", price = 30, gems = 10 },
            new Offer { id = "gems-60", price = 128, gems = 60 },
        };

        public static void Run()
        {
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            var camera = new GameObject("Camera", typeof(Camera)).GetComponent<Camera>();
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(.09f, .1f, .12f);
            new GameObject("EventSystem", typeof(EventSystem), typeof(StandaloneInputModule));
            var canvas = new GameObject("Canvas", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
            canvas.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
            var scaler = canvas.GetComponent<CanvasScaler>();
            scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
            scaler.referenceResolution = new Vector2(750, 1334);
            scaler.screenMatchMode = CanvasScaler.ScreenMatchMode.Expand;

            var window = (GameObject)PrefabUtility.InstantiatePrefab(AssetDatabase.LoadAssetAtPath<GameObject>(Converted), canvas.transform);
            window.name = "ShopWindow";
            var page = window.AddComponent<ShopPage>();
            page.rows = Offers.Select((offer, index) => Row(window.transform.Find("Item" + (index + 1)), offer)).ToArray();
            page.on = window.transform.Find("Item1/Buy").GetComponent<Image>().sprite;
            page.off = window.transform.Find("Item1").GetComponent<Image>().sprite;
            page.wallet = Label(window.transform, "Wallet", new Vector2(0, 300), new Vector2(600, 50), 32);
            page.gained = Label(window.transform, "Gained", new Vector2(0, -230), new Vector2(540, 44), 32);
            page.gained.color = new Color(1f, .85f, .4f);
            PrefabUtility.SaveAsPrefabAssetAndConnect(window, Folder + "ShopWindow.prefab", InteractionMode.AutomatedAction);
            EditorSceneManager.SaveScene(scene, Folder + "Shop.unity");

            EditorBuildSettings.scenes = new[] { new EditorBuildSettingsScene(Folder + "Shop.unity", true) };
            PlayerSettings.companyName = "GREA";
            PlayerSettings.productName = "Remake Shop";
            PlayerSettings.SetApplicationIdentifier(UnityEditor.Build.NamedBuildTarget.Standalone, "org.grea.samples.remakeshop");
            PlayerSettings.runInBackground = true;
            AssetDatabase.SaveAssets();
        }

        static ShopPage.Row Row(Transform item, Offer offer)
        {
            var image = item.Find("Buy").GetComponent<Image>();
            image.raycastTarget = true;
            var button = image.gameObject.TryGetComponent<Button>(out var existing) ? existing : image.gameObject.AddComponent<Button>();
            button.targetGraphic = image;
            button.transition = Selectable.Transition.None;     // ShopPage shows the states.
            return new ShopPage.Row
            {
                offer = offer,
                buy = button,
                price = button.transform.Find("Price").gameObject,
                caption = Label(button.transform, "Caption", Vector2.zero, new Vector2(130, 50), 26),
            };
        }

        static Text Label(Transform parent, string name, Vector2 at, Vector2 size, int points)
        {
            var label = new GameObject(name, typeof(RectTransform), typeof(Text)).GetComponent<Text>();
            label.transform.SetParent(parent, false);
            label.rectTransform.anchoredPosition = at;
            label.rectTransform.sizeDelta = size;
            label.font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            label.fontSize = points;
            label.alignment = TextAnchor.MiddleCenter;
            label.raycastTarget = false;
            return label;
        }
    }
}
