using System;
using System.Threading.Tasks;
using Grea.Game.Contracts;
using UnityEngine;

// The record is a PlatformStandIns until those are removed with the old platform ports.
#pragma warning disable 618
namespace Grea.Game.Runtime
{
    // IDevice on Unity: the system clipboard, the screen sleep timeout, handheld vibration and quitting. In an
    // automated run (batch mode by default) every operation only goes to the stand-ins: the system clipboard, the
    // screen and the process belong to the person at the machine, and a test must not quit the editor.
    public sealed class UnityDevice : IDevice
    {
        readonly PlatformStandIns record;

        public UnityDevice(PlatformStandIns record = null, bool? automated = null)
        {
            Automated = automated ?? Application.isBatchMode;
            this.record = record ?? new PlatformStandIns();
        }

        public bool Automated { get; }
        // The calls an automated run kept instead of performing.
        public PlatformStandIns Record => record;

        public event Action BackPressed
        {
            add => record.BackPressed += value;
            remove => record.BackPressed -= value;
        }

        // The host reports the platform's back button (Escape on Android).
        public void PressBack() => record.PressBack();

        public Task<PlatformResult> SetClipboard(string text)
        {
            if (Automated) return record.SetClipboard(text);
            GUIUtility.systemCopyBuffer = text ?? "";
            return Task.FromResult(PlatformResult.Success());
        }

        public void KeepScreenOn(bool on)
        {
            if (Automated) { record.KeepScreenOn(on); return; }
            Screen.sleepTimeout = on ? SleepTimeout.NeverSleep : SleepTimeout.SystemSetting;
        }

        public void Vibrate(int milliseconds)
        {
            if (Automated) { record.Vibrate(milliseconds); return; }
#if UNITY_IOS || UNITY_ANDROID
            Handheld.Vibrate();
#endif
        }

        public void Exit()
        {
            if (Automated) { record.Exit(); return; }
            Application.Quit();
        }
    }
}
