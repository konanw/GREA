using System.Runtime.CompilerServices;
using UnityEngine;

namespace Grea
{
    [AddComponentMenu("")]
    public sealed class Creator24SortOrder : MonoBehaviour
    {
        sealed class NodeOrder { internal double value; }
        static readonly ConditionalWeakTable<GameObject,NodeOrder> nodeOrders = new ConditionalWeakTable<GameObject,NodeOrder>();
        [SerializeField] double order;

        internal double Value
        {
            get => order;
            set
            {
                order = value;
                if (Application.isPlaying && isActiveAndEnabled) Publish(order);
            }
        }

        internal static double Of(GameObject node) => nodeOrders.TryGetValue(node, out var current) ? current.value : 0;
        void Publish(double value) => nodeOrders.GetOrCreateValue(gameObject).value = value;
        void OnEnable() { if (Application.isPlaying) Publish(order); }
        void OnDisable() { if (Application.isPlaying) Publish(0); }
    }
}
