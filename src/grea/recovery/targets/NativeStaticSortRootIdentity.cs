using UnityEngine;

namespace Grea.StaticSortQueueProxy
{
    [AddComponentMenu("")]
    public sealed class NativeStaticSortRootIdentity : MonoBehaviour
    {
        public string sourceId, nativeId;
        public bool enabledInSource;
    }
}
