using Grea.Game.Contracts;
using Grea.Game.Runtime;
using NUnit.Framework;
using UnityEngine;

namespace Grea.Game.Tests
{
    public sealed class UnityDeviceTests
    {
        [Test]
        public void An_automated_run_only_records_device_operations_and_leaves_the_machine_alone()
        {
            var device = new UnityDevice(automated: true);
            string clipboard = GUIUtility.systemCopyBuffer;
            int sleep = Screen.sleepTimeout;
            Assert.AreEqual(PlatformOutcome.Unavailable, device.SetClipboard("grea-device-test").Result.Outcome);
            device.KeepScreenOn(true);
            device.Vibrate(30);
            device.Exit();
            Assert.AreEqual(clipboard, GUIUtility.systemCopyBuffer, "the system clipboard is untouched");
            Assert.AreEqual(sleep, Screen.sleepTimeout);
            Assert.AreEqual(4, device.Record.Calls.Count);
            Assert.AreEqual("device.Exit", device.Record.Calls[3].Operation);
            int back = 0;
            device.BackPressed += () => back++;
            device.PressBack();
            Assert.AreEqual(1, back);
            // Batch mode is an automated run unless the project says otherwise.
            Assert.AreEqual(Application.isBatchMode, new UnityDevice().Automated);
        }
    }
}
