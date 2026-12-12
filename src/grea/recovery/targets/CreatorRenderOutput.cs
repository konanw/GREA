using UnityEngine;

namespace Grea
{
    public static class CreatorRenderOutput
    {
        public static RenderTexture Target { get; set; }
        public static int Width => Target ? Target.width : Screen.width;
        public static int Height => Target ? Target.height : Screen.height;
        public static Rect SafeArea => Target ? new Rect(0, 0, Target.width, Target.height) : Screen.safeArea;
    }
}
