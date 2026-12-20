using System;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.UI;
using TMPro;

namespace Game.Presentation
{
    /// <summary>Shows how a Button or Toggle is being used: through the pages of a state group, by scaling or by darkening.</summary>
    [RequireComponent(typeof(Selectable))]
    public sealed class ButtonStates : MonoBehaviour, IPointerDownHandler, IPointerUpHandler, IPointerEnterHandler, IPointerExitHandler, IPointerClickHandler
    {
        enum Look { Up, Down, Over, SelectedOver, Disabled, SelectedDisabled }

        [SerializeField] ViewStates states;
        [SerializeField] int group = -1;
        [Tooltip("One of several choices: clicking it again does not switch it off.")]
        [SerializeField] bool radio;
        [Tooltip("Page for up, down, over, selected over, disabled and selected disabled; -1 when the view has none.")]
        [SerializeField] int[] pages = Array.Empty<int>();
        [SerializeField] float downScale = 1;
        [SerializeField] float downBrightness = 1;
        [SerializeField] Graphic[] darkened = Array.Empty<Graphic>();
        [SerializeField] TMP_Text title;
        [SerializeField] IconSlot icon;
        [SerializeField] bool hasSelectedTitle;
        [SerializeField, TextArea] string normalTitle;
        [SerializeField, TextArea] string selectedTitle;
        [SerializeField] Sprite normalIcon;
        [SerializeField] Sprite selectedIcon;
        [SerializeField] AudioClip sound;
        [SerializeField, Range(0, 1)] float volume = 1;

        [Tooltip("Looks disabled but still takes clicks.")]
        [SerializeField] bool dimmed;

        Selectable control;
        bool pressed, over, scaled, interactable = true;

        Toggle Choice => Control as Toggle;
        Selectable Control => control ? control : control = GetComponent<Selectable>();

        /// <summary>Plays a click sound. Replace it to send the sounds through the game's own audio.</summary>
        public static Action<AudioClip, float> PlaySound = (clip, loudness) => AudioSource.PlayClipAtPoint(clip, Vector3.zero, loudness);

        public bool Dimmed
        {
            get => dimmed;
            set
            {
                dimmed = value;
                Refresh();
            }
        }

        void Awake()
        {
            if (!Choice) return;
            Choice.onValueChanged.AddListener(on =>
            {
                if (!on && radio && (!Choice.group || !Choice.group.AnyTogglesOn())) Choice.SetIsOnWithoutNotify(true);
                Refresh();
            });
        }

        void OnEnable()
        {
            pressed = over = false;
            Refresh();
        }

        void Update()
        {
            if (interactable != Control.IsInteractable()) Refresh();
        }

        public void OnPointerDown(PointerEventData data)
        {
            if (data.button != PointerEventData.InputButton.Left || Choice) return;
            pressed = true;
            Refresh();
        }

        public void OnPointerUp(PointerEventData data)
        {
            pressed = false;
            Refresh();
        }

        public void OnPointerEnter(PointerEventData data)
        {
            over = !Application.isMobilePlatform;
            Refresh();
        }

        public void OnPointerExit(PointerEventData data)
        {
            over = false;
            Refresh();
        }

        public void OnPointerClick(PointerEventData data)
        {
            if (sound && Control.IsInteractable()) PlaySound?.Invoke(sound, volume);
        }

        /// <summary>Shows the current state again, for example after the toggle was set without its event.</summary>
        public void Refresh()
        {
            interactable = Control.IsInteractable();
            var selected = Choice && Choice.isOn;
            var hover = over && Has(Look.Over);
            var look = (!interactable || dimmed) && Has(Look.Disabled) ? selected || pressed ? Look.SelectedDisabled : Look.Disabled
                : selected ? hover ? Look.SelectedOver : Look.Down
                : pressed ? Look.Down : hover ? Look.Over : Look.Up;
            if (states && group >= 0) states.SetPage(group, Mathf.Max(0, pages[(int)look]));
            var down = look == Look.Down || look == Look.SelectedOver || look == Look.SelectedDisabled;
            if (downBrightness < 1)
                foreach (var graphic in darkened)
                    if (graphic) graphic.color = down ? new Color(downBrightness, downBrightness, downBrightness, graphic.color.a) : new Color(1, 1, 1, graphic.color.a);
            if (downScale != 1 && down != scaled)
            {
                scaled = down;
                transform.localScale *= down ? downScale : 1 / downScale;
            }
            if (title && hasSelectedTitle) title.text = selected ? selectedTitle : normalTitle;
            if (icon && selectedIcon) icon.Show(selected ? selectedIcon : normalIcon);
        }

        bool Has(Look look) => group >= 0 && (int)look < pages.Length && pages[(int)look] >= 0;
    }
}
