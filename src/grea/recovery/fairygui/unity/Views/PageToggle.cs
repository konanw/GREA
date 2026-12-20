using UnityEngine;
using UnityEngine.UI;

namespace Game.Presentation
{
    /// <summary>Ties a button to one page of a view: choosing it opens the page, and it shows as chosen while that page is open.</summary>
    [RequireComponent(typeof(Selectable))]
    public sealed class PageToggle : MonoBehaviour
    {
        [SerializeField] ViewStates states;
        [SerializeField] int group;
        [SerializeField] int page;
        [SerializeField] bool radio;

        void Awake()
        {
            var choice = GetComponent<Toggle>();
            if (choice) choice.onValueChanged.AddListener(Chosen);
            else if (TryGetComponent(out Button button)) button.onClick.AddListener(() => states.SetPage(group, page));
        }

        void Chosen(bool on)
        {
            if (on) states.SetPage(group, page);
            // Switching off a check button leaves its page; a radio button stays until another one is chosen.
            else if (states.PageOf(group) == page)
            {
                if (!radio) states.SetPage(group, page > 0 ? 0 : 1);
                Refresh();
            }
        }

        void OnEnable()
        {
            if (!states) return;
            states.PageChanged += OnPageChanged;
            Refresh();
        }

        void OnDisable()
        {
            if (states) states.PageChanged -= OnPageChanged;
        }

        void OnPageChanged(int changed, int now)
        {
            if (changed == group) Refresh();
        }

        /// <summary>Takes over the page that is open now.</summary>
        public void Refresh()
        {
            if (!states || !TryGetComponent(out Toggle choice)) return;
            choice.SetIsOnWithoutNotify(states.PageOf(group) == page);
            if (TryGetComponent(out ButtonStates look)) look.Refresh();
        }
    }
}
