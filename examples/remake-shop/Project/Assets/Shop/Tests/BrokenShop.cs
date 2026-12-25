using System.Collections;
using UnityEngine;

namespace Remake
{
    /// <summary>A shop that buys for the player when nobody touches it. The acceptance must fail on it.</summary>
    sealed class BrokenShop : MonoBehaviour
    {
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        static void Install()
        {
            if (System.Environment.GetEnvironmentVariable("SHOP_BROKEN") == "buys-by-itself")
                new GameObject(nameof(BrokenShop)).AddComponent<BrokenShop>();
        }

        IEnumerator Start()
        {
            yield return new WaitForSecondsRealtime(3);
            var buy = FindAnyObjectByType<ShopPage>().rows[0].buy;
            buy.onClick.Invoke();
            yield return null;
            buy.onClick.Invoke();
        }
    }
}
