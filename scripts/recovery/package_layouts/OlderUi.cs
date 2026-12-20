// Serialized fields of public uGUI classes as com.unity.ugui 1.0.0 declared them, where the current package differs.
// Only names, types and order matter: a Player records a hash of them for every class.
using SF = UnityEngine.SerializeField;

namespace UnityEngine.UI
{
    public class LayoutElement : MonoBehaviour
    {
        [SF] bool m_IgnoreLayout;
        [SF] float m_MinWidth, m_MinHeight, m_PreferredWidth, m_PreferredHeight, m_FlexibleWidth, m_FlexibleHeight;
        [SF] int m_LayoutPriority;
    }

    public class MaskableGraphic : MonoBehaviour
    {
        [System.Serializable] public class CullStateChangedEvent : Events.UnityEvent<bool> { }
        [SF] protected Material m_Material;
        [SF] Color m_Color;
        [SF] bool m_RaycastTarget;
        [SF] Vector4 m_RaycastPadding;
        [SF] bool m_Maskable;
        [SF] CullStateChangedEvent m_OnCullStateChanged;
    }
}

namespace UnityEngine.EventSystems
{
    public class StandaloneInputModule : MonoBehaviour
    {
        [SF] bool m_SendPointerHoverToParent;
        [SF] string m_HorizontalAxis, m_VerticalAxis, m_SubmitButton, m_CancelButton;
        [SF] float m_InputActionsPerSecond, m_RepeatDelay;
        [SF] bool m_ForceModuleActive;
    }
}
