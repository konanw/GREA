using System;

namespace Ferry.Services
{
    // Where an app looks for newer content. The build writes it into the scene (Editor/Updates); without a builtin version the scene has the content itself.
    [Serializable]
    public sealed class ContentSettings
    {
        public string server = "", channel = "", builtin = "";
        public int build;       // Of the app; the channel offers each build only content that fits its code.
    }

    // The screen before there is any content. Texts are keys of the label tables.
    public interface ILoadingScreen
    {
        void Say(string key, params string[] values);
        void Progress(float share);     // Below 0: no bar.
        bool Skipped { get; }           // The player does not want to wait for the download.
    }
}
