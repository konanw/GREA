using System.Collections;
using UnityEngine;
using UnityEngine.UI;

// Test fixture for autoplay: a level button on the main window opens a battle that pauses for a skill choice, ends with
// a victory popup and, on even levels, a reward popup. After the second win an unannounced promo window appears once.
public sealed class FixtureLevels : MonoBehaviour
{
    public static int Won { get; private set; }

    Font font;
    GameObject battle, skill, victory, reward, promo;
    Text progress, battleLabel;
    bool picked;

    void Start()
    {
        font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
        var canvas = GameObject.Find("Canvas").transform;
        var main = canvas.Find("MainWindow");
        progress = Label(main, "Progress", "已通过 0 关", new Vector2(0, 300), new Vector2(600, 80));
        Button(main, "PlayButton", "闯关", new Vector2(0, -200), () => StartCoroutine(Battle()));

        battle = Panel(canvas, "BattleWindow", new Color(0.35f, 0.15f, 0.15f));
        battleLabel = Label(battle.transform, "Title", "", new Vector2(0, 500), new Vector2(600, 80));
        skill = Panel(canvas, "SkillPopup", new Color(0, 0, 0, 0.6f));
        Button(skill.transform, "SkillAttack", "攻击", new Vector2(0, 150), () => Pick());
        Button(skill.transform, "SkillGuard", "防御", new Vector2(0, 0), () => Pick());
        Button(skill.transform, "SkillHeal", "治疗", new Vector2(0, -150), () => Pick());
        victory = Panel(canvas, "VictoryPopup", new Color(0.1f, 0.3f, 0.1f, 0.9f));
        Label(victory.transform, "Title", "胜利", new Vector2(0, 200), new Vector2(400, 80));
        Button(victory.transform, "ContinueButton", "继续", new Vector2(0, -100), Continue);
        reward = Panel(canvas, "RewardPopup", new Color(0.3f, 0.3f, 0.1f, 0.9f));
        Button(reward.transform, "ClaimButton", "领取", new Vector2(0, -100), () => reward.SetActive(false));
        promo = Panel(canvas, "PromoWindow", new Color(0.1f, 0.1f, 0.4f, 0.95f));
        Button(promo.transform, "m_btnConfirm", "×", new Vector2(250, 550), () => promo.SetActive(false));
        // A permanent layer without buttons, like an effect or cursor layer: never a popup to close.
        var decoration = Panel(canvas, "DecorationLayer", Color.clear);
        decoration.GetComponent<Image>().raycastTarget = false;
        foreach (var window in new[] { battle, skill, victory, reward, promo })
            window.SetActive(false);
    }

    IEnumerator Battle()
    {
        battle.SetActive(true);
        battleLabel.text = $"第 {Won + 1} 关";
        yield return new WaitForSecondsRealtime(0.4f);
        picked = false;
        skill.SetActive(true);
        // The battle waits for the player's choice, as a real skill pick would.
        while (!picked)
            yield return null;
        yield return new WaitForSecondsRealtime(0.8f);
        victory.SetActive(true);
    }

    void Pick()
    {
        picked = true;
        skill.SetActive(false);
    }

    void Continue()
    {
        victory.SetActive(false);
        battle.SetActive(false);
        Won++;
        progress.text = $"已通过 {Won} 关";
        if (Won % 2 == 0)
            reward.SetActive(true);
        if (Won == 2)
            promo.SetActive(true);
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

    Text Label(Transform parent, string name, string value, Vector2 position, Vector2 size)
    {
        var node = new GameObject(name, typeof(RectTransform), typeof(Text));
        var rect = (RectTransform)node.transform;
        rect.SetParent(parent, false);
        rect.anchoredPosition = position;
        rect.sizeDelta = size;
        var text = node.GetComponent<Text>();
        text.font = font; text.fontSize = 36; text.alignment = TextAnchor.MiddleCenter; text.text = value;
        text.raycastTarget = false;
        return text;
    }

    void Button(Transform parent, string name, string caption, Vector2 position, UnityEngine.Events.UnityAction click)
    {
        var node = new GameObject(name, typeof(RectTransform), typeof(Image), typeof(Button));
        var rect = (RectTransform)node.transform;
        rect.SetParent(parent, false);
        rect.anchoredPosition = position;
        rect.sizeDelta = new Vector2(200, 90);
        node.GetComponent<Image>().color = new Color(0.4f, 0.7f, 0.4f);
        node.GetComponent<Button>().onClick.AddListener(click);
        Label(node.transform, "Label", caption, Vector2.zero, new Vector2(200, 90)).color = Color.black;
    }
}
