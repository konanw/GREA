using Grea.Foundation.Runtime;
using UnityEngine;

namespace Ferry.Presentation
{
    // Keeps its children inside the part of the screen without notches, rounded corners and the buttons of a mini-game platform.
    public sealed class SafeRect : MonoBehaviour
    {
        Rect applied; Vector2Int screen;

        void OnEnable() => Apply();
        void Update() { if (applied != SafeScreen.Area || screen.x != Screen.width || screen.y != Screen.height) Apply(); }

        void Apply()
        {
            applied = SafeScreen.Area; screen = new Vector2Int(Screen.width, Screen.height);
            if (screen.x <= 0 || screen.y <= 0 || applied.width <= 0) return;
            var rect = (RectTransform)transform;
            rect.anchorMin = new Vector2(applied.xMin / screen.x, applied.yMin / screen.y);
            rect.anchorMax = new Vector2(Mathf.Min(1, applied.xMax / screen.x), Mathf.Min(1, applied.yMax / screen.y));
            rect.offsetMin = rect.offsetMax = Vector2.zero;
        }
    }
}
