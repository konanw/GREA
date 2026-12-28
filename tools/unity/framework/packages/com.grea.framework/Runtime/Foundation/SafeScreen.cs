using UnityEngine;

namespace Grea.Foundation.Runtime
{
    // The part of the screen where the interface can lie, in pixels from the bottom left corner like Screen.safeArea.
    // In a mini-game Unity reports the whole screen. There this asks the platform: notches and rounded corners, and in
    // portrait everything down to its own buttons in the top right corner, which cover the game and take its touches.
    public static class SafeScreen
    {
#if UNITY_WEBGL && !UNITY_EDITOR
        // Shares of the window: left, bottom, right, top. 0: an ordinary web page.
        [System.Runtime.InteropServices.DllImport("__Internal")] static extern int GreaSafeArea(float[] shares, int count);
        static readonly float[] shares = new float[4];
        public static Rect Area => GreaSafeArea(shares, shares.Length) != 0 ? Pixels(shares, Screen.width, Screen.height) : Screen.safeArea;
#else
        public static Rect Area => Screen.safeArea;
#endif
        public static Rect Pixels(float[] shares, int width, int height) =>
            Rect.MinMaxRect(shares[0] * width, shares[1] * height, shares[2] * width, shares[3] * height);
    }
}
