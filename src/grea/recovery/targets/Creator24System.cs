using UnityEngine;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    public static class Creator24System
    {
        public static void Open()
        {
            string platform, os;
            switch (Application.platform) {
                case RuntimePlatform.OSXEditor: case RuntimePlatform.OSXPlayer: platform = "MACOS"; os = "OS_OSX"; break;
                case RuntimePlatform.WindowsEditor: case RuntimePlatform.WindowsPlayer: platform = "WIN32"; os = "OS_WINDOWS"; break;
                case RuntimePlatform.LinuxEditor: case RuntimePlatform.LinuxPlayer: platform = "LINUX"; os = "OS_LINUX"; break;
                case RuntimePlatform.Android: platform = "ANDROID"; os = "OS_ANDROID"; break;
                case RuntimePlatform.IPhonePlayer: platform = "IPHONE"; os = "OS_IOS"; break;
                default: platform = "UNKNOWN"; os = "OS_UNKNOWN"; break;
            }
            var sys = (object)V.Index((object)V.GlobalValue("cc"), "sys");
            CreatorSystem.Open(platform, V.ToStringValue((object)V.Index(sys, os)), false);
        }
    }
}
