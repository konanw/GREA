using UnityEngine;
using UnityEngine.UI;
using TMPro;

namespace Game.Presentation
{
    /// <summary>Writes the value of a Slider or progress bar.</summary>
    [RequireComponent(typeof(Slider))]
    public sealed class ValueLabel : MonoBehaviour
    {
        public enum Style { Percent, ValueAndMax, Value, Max }

        [SerializeField] TMP_Text label;
        [SerializeField] Style style;

        void OnEnable()
        {
            GetComponent<Slider>().onValueChanged.AddListener(Write);
            Refresh();
        }

        void OnDisable() => GetComponent<Slider>().onValueChanged.RemoveListener(Write);

        public void Refresh() => Write(GetComponent<Slider>().value);

        void Write(float value)
        {
            if (!label) return;
            var bar = GetComponent<Slider>();
            switch (style)
            {
                case Style.Percent: label.text = Mathf.FloorToInt(bar.normalizedValue * 100) + "%"; break;
                case Style.ValueAndMax: label.text = Mathf.RoundToInt(value) + "/" + Mathf.RoundToInt(bar.maxValue); break;
                case Style.Value: label.text = Mathf.RoundToInt(value).ToString(); break;
                case Style.Max: label.text = Mathf.RoundToInt(bar.maxValue).ToString(); break;
            }
        }
    }
}
