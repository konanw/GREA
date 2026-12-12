using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    internal static class Creator38System
    {
        internal static void Open()
        {
            var os = new Record {
                {"UNKNOWN", "Unknown"}, {"IOS", "iOS"}, {"ANDROID", "Android"}, {"WINDOWS", "Windows"},
                {"LINUX", "Linux"}, {"OSX", "OS X"}, {"OHOS", "OHOS"}, {"OPENHARMONY", "OpenHarmony"}
            };
            var platforms = Strings("UNKNOWN EDITOR_PAGE EDITOR_CORE MOBILE_BROWSER DESKTOP_BROWSER WIN32 ANDROID IOS MACOS OHOS OPENHARMONY " +
                "WECHAT_GAME WECHAT_MINI_PROGRAM XIAOMI_QUICK_GAME ALIPAY_MINI_GAME TAOBAO_CREATIVE_APP TAOBAO_MINI_GAME BYTEDANCE_MINI_GAME " +
                "OPPO_MINI_GAME VIVO_MINI_GAME HUAWEI_QUICK_GAME MIGU_MINI_GAME HONOR_MINI_GAME SUD_MINI_GAME SUDV2_MINI_GAME");
            var features = Strings("WEBP IMAGE_BITMAP WEB_VIEW VIDEO_PLAYER SAFE_AREA HPE INPUT_TOUCH EVENT_KEYBOARD EVENT_MOUSE EVENT_TOUCH " +
                "EVENT_ACCELEROMETER EVENT_GAMEPAD EVENT_HANDLE EVENT_HMD EVENT_HANDHELD WASM");
            var languages = Entries("UNKNOWN=unknown ENGLISH=en CHINESE=zh FRENCH=fr ITALIAN=it GERMAN=de SPANISH=es DUTCH=du RUSSIAN=ru " +
                "KOREAN=ko JAPANESE=ja HUNGARIAN=hu PORTUGUESE=pt ARABIC=ar NORWEGIAN=no POLISH=pl TURKISH=tr UKRAINIAN=uk ROMANIAN=ro BULGARIAN=bg HINDI=hi");
            var browsers = Entries("UNKNOWN=unknown WECHAT=wechat ANDROID=androidbrowser IE=ie EDGE=edge QQ=qqbrowser MOBILE_QQ=mqqbrowser " +
                "UC=ucbrowser UCBS=ucbs BROWSER_360=360browser BAIDU_APP=baiduboxapp BAIDU=baidubrowser MAXTHON=maxthon OPERA=opera OUPENG=oupeng " +
                "MIUI=miuibrowser FIREFOX=firefox SAFARI=safari CHROME=chrome LIEBAO=liebao QZONE=qzone SOUGOU=sogou HUAWEI=huawei");
            string platform, operatingSystem;
            switch (Application.platform) {
                case RuntimePlatform.OSXEditor: case RuntimePlatform.OSXPlayer: platform = "MACOS"; operatingSystem = "OSX"; break;
                case RuntimePlatform.WindowsEditor: case RuntimePlatform.WindowsPlayer: platform = "WIN32"; operatingSystem = "WINDOWS"; break;
                case RuntimePlatform.LinuxEditor: case RuntimePlatform.LinuxPlayer: platform = "UNKNOWN"; operatingSystem = "LINUX"; break;
                case RuntimePlatform.Android: platform = "ANDROID"; operatingSystem = "ANDROID"; break;
                case RuntimePlatform.IPhonePlayer: platform = "IOS"; operatingSystem = "IOS"; break;
                default: platform = "UNKNOWN"; operatingSystem = "UNKNOWN"; break;
            }
            V.BindHostPath("cc.sys", new Record());
            CreatorSystem.Bind("OS", os);
            CreatorSystem.Bind("Platform", platforms);
            CreatorSystem.Bind("Feature", features);
            CreatorSystem.Bind("Language", languages);
            CreatorSystem.Bind("BrowserType", browsers);
            CreatorSystem.Bind("localStorage", (object)V.GlobalValue("localStorage"));
            CreatorSystem.Open(platform, V.ToStringValue((object)V.Index(os, operatingSystem)), true);
        }

        static Record Strings(string names)
        {
            var result = new Record();
            foreach (string name in names.Split(' ')) result.Add(name, name);
            return result;
        }

        static Record Entries(string values)
        {
            var result = new Record();
            foreach (string value in values.Split(' ')) {
                var pair = value.Split('=');
                result.Add(pair[0], pair[1]);
            }
            return result;
        }
    }
}
