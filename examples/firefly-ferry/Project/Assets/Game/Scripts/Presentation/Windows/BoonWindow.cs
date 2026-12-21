using System.Linq;
using Ferry.Config;
using UnityEngine;
using UnityEngine.UI;

namespace Ferry.Presentation
{
    // One of three boons.
    public sealed class BoonWindow : FerryWindow
    {
        public UiCell[] cards; public Text tags;
        static readonly Color[] Tints = { new Color(1, .62f, .35f), new Color(.45f, .78f, 1), new Color(.55f, .95f, .75f), new Color(1, .88f, .4f) };
        BattleWindow battle; bool chosen;
        public static Color Tint(BoonTag tag) => Tints[(int)tag];

        protected override void Build() { for (int i = 0; i < cards.Length; i++) { int index = i; Bind(cards[i].button, () => Choose(index), "boon"); } }

        protected override void Opened()
        {
            chosen = false;
            for (int i = 0; i < cards.Length; i++) { var card = (RectTransform)cards[i].transform; float late = i * .09f; int rarity = battle.Voyage.Offer != null && i < battle.Voyage.Offer.Count ? battle.Voyage.Offer[i].Rarity : 0; var tint = cards[i].mark.color; bool seen = false; card.localScale = Vector3.zero; Motion.Run(card, .34f + late, t => { if (!seen && rarity > 0 && t * (.34f + late) >= late + .1f) { seen = true; App.Shine.Arrive(card, tint, rarity); } card.localScale = Vector3.one * Mathf.LerpUnclamped(.4f, 1, Motion.Back(Mathf.Clamp01((t * (.34f + late) - late) / .34f))) * (t * (.34f + late) < late ? 0 : 1); }); }
        }

        protected override void Refresh()
        {
            battle = (BattleWindow)Data;
            var offer = battle.Voyage.Offer; if (offer == null) return;
            for (int i = 0; i < cards.Length; i++)
            {
                cards[i].gameObject.SetActive(i < offer.Count); if (i >= offer.Count) continue;
                var boon = offer[i]; battle.Voyage.Boons.TryGetValue(boon.Id, out int have);
                cards[i].picture.sprite = App.Content.Picture("Boons/" + boon.Icon); cards[i].title.text = App.T("boon." + boon.Id); cards[i].detail.text = App.Effects(boon.Effects);
                cards[i].count.text = have == 0 ? App.T("tag." + boon.Tag) : App.T("tag." + boon.Tag) + "  " + App.T("boon.have", have, boon.Most); cards[i].count.color = Tint(boon.Tag); cards[i].mark.color = Tint(boon.Tag);
                for (int s = 0; s < cards[i].stars.Length; s++) cards[i].stars[s].gameObject.SetActive(s < boon.Rarity);
            }
            int need = App.Session.Tables.All.Rules.Resonance;
            tags.text = string.Join("   ", System.Enum.GetValues(typeof(BoonTag)).Cast<BoonTag>().Select(tag => "<color=#" + ColorUtility.ToHtmlStringRGB(Tint(tag)) + ">" + App.T("tag.progress", App.T("tag." + tag), Mathf.Min(need, battle.Voyage.TagCount(tag)), need) + "</color>"));
        }

        void Choose(int index)
        {
            if (chosen || battle.Voyage?.Offer == null) return;
            chosen = true; App.Shine.Raise((RectTransform)cards[index].transform, cards[index].mark.color); Close(); battle.Choose(index);
        }
    }
}
