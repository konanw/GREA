using System;
using System.Collections.Generic;
using System.Linq;
using Grea.Foundation.Contracts;
using Grea.Game.Contracts;
using Grea.Game.Platform;
using NUnit.Framework;

// The old platform ports stay covered until they are removed.
#pragma warning disable 618
namespace Grea.Game.Tests
{
    public sealed class PlatformPortsTests
    {
        [Test]
        public void Stand_ins_record_every_call_and_give_nothing_a_platform_would_have_to_grant()
        {
            var diagnostics = new DiagnosticBuffer();
            var platform = new PlatformStandIns(diagnostics);
            var data = new Dictionary<string, object> { ["level"] = 3.0 };
            platform.Track("energy_WindowShow", data);
            // Anything that could hand the player something is unavailable without a platform.
            Assert.AreEqual(PlatformOutcome.Unavailable, platform.Login(null).Result.Outcome);
            Assert.AreEqual(PlatformOutcome.Unavailable, platform.Pay("gem_60", null).Result.Outcome);
            Assert.AreEqual(PlatformOutcome.Unavailable, platform.Show(AdKind.RewardedVideo, "energy").Result.Outcome);
            Assert.AreEqual(PlatformOutcome.Unavailable, platform.Share("invite").Result.Outcome);
            Assert.IsFalse(platform.HasPermission().Result);
            Assert.AreEqual(PlatformOutcome.Unavailable, platform.Invoke("miniProgram.navigateTo", new object[] { "x" }).Result.Outcome);
            // Device operations only record.
            Assert.AreEqual(PlatformOutcome.Unavailable, platform.SetClipboard("code").Result.Outcome);
            platform.KeepScreenOn(true);
            platform.Exit();

            CollectionAssert.AreEqual(new[] { "analytics.Track", "account.Login", "payment.Pay", "ads.Show", "share.Share", "notifications.HasPermission",
                                              "extension.miniProgram.navigateTo", "device.SetClipboard", "device.KeepScreenOn", "device.Exit" },
                                      platform.Calls.Select(c => c.Operation).ToArray());
            Assert.AreSame(data, platform.Calls[0].Arguments[1], "arguments stay in memory as given");
            Assert.AreEqual("gem_60", platform.Calls[2].Arguments[0]);
            Assert.AreEqual(AdKind.RewardedVideo, platform.Calls[3].Arguments[0]);
            Assert.IsNull(platform.Calls[0].Outcome);
            // The diagnostic buffer gets the operation and the outcome, never the arguments.
            var events = diagnostics.Snapshot();
            Assert.AreEqual(10, events.Length);
            Assert.AreEqual("platform", events[3].Module);
            Assert.AreEqual("ads.Show", events[3].OperationId);
            Assert.AreEqual("unavailable", events[3].Code);
            Assert.AreEqual("recorded", events[0].Code);
        }

        [Test]
        public void Scripted_results_come_in_order_then_the_operation_is_unavailable_again()
        {
            var platform = new PlatformStandIns();
            platform.Script("ads.Show", PlatformResult.Success("reward"), PlatformResult.Canceled());
            platform.Script("notifications.HasPermission", PlatformResult.Success());
            platform.Script("extension.miniProgram.navigateTo", PlatformResult.Failure("denied"));
            var first = platform.Show(AdKind.RewardedVideo, "energy").Result;
            Assert.IsTrue(first.Succeeded);
            Assert.AreEqual("reward", first.Data);
            Assert.AreEqual(PlatformOutcome.Canceled, platform.Show(AdKind.Interstitial, "level").Result.Outcome);
            Assert.AreEqual(PlatformOutcome.Unavailable, platform.Show(AdKind.RewardedVideo, "energy").Result.Outcome);
            Assert.IsTrue(platform.HasPermission().Result);
            Assert.IsFalse(platform.HasPermission().Result);
            var failed = platform.Invoke("miniProgram.navigateTo", null).Result;
            Assert.AreEqual(PlatformOutcome.Failed, failed.Outcome);
            Assert.AreEqual("denied", failed.Error);
            // Scripts are per operation: another operation is untouched.
            Assert.AreEqual(PlatformOutcome.Unavailable, platform.Login(null).Result.Outcome);
            CollectionAssert.AreEqual(new PlatformOutcome?[] { PlatformOutcome.Succeeded, PlatformOutcome.Canceled, PlatformOutcome.Unavailable },
                                      platform.Calls.Take(3).Select(c => c.Outcome).ToArray());
            Assert.Throws<ArgumentException>(() => platform.Script("", PlatformResult.Success()));
            Assert.Throws<ArgumentNullException>(() => platform.Script("ads.Show", (PlatformResult)null));
        }

        [Test]
        public void Platform_events_reach_subscribers_and_the_record_keeps_only_recent_calls()
        {
            var diagnostics = new DiagnosticBuffer();
            var platform = new PlatformStandIns(diagnostics, capacity: 2);
            var seen = new List<string>();
            platform.Shown += () => seen.Add("shown");
            platform.Hidden += () => seen.Add("hidden");
            platform.MemoryWarning += () => seen.Add("memory");
            platform.AudioInterruptionBegan += () => seen.Add("audio-began");
            platform.AudioInterruptionEnded += () => seen.Add("audio-ended");
            platform.Resized += (w, h) => seen.Add("resized " + w + "x" + h);
            platform.BackPressed += () => seen.Add("back");
            platform.RaiseHidden();
            platform.RaiseShown();
            platform.RaiseMemoryWarning();
            platform.RaiseAudioInterruption(true);
            platform.RaiseAudioInterruption(false);
            platform.RaiseResized(750, 1334);
            platform.PressBack();
            CollectionAssert.AreEqual(new[] { "hidden", "shown", "memory", "audio-began", "audio-ended", "resized 750x1334", "back" }, seen);

            Assert.IsNull(platform.RequestShare(), "nothing to share before the project says what");
            platform.OnShareRequested(() => "invite");
            Assert.AreEqual("invite", platform.RequestShare());
            platform.Track("a", null);
            platform.Track("b", null);
            CollectionAssert.AreEqual(new[] { "analytics.Track", "analytics.Track" }, platform.Calls.Select(c => c.Operation).ToArray());
            Assert.AreEqual("b", platform.Calls[1].Arguments[0]);
            // A name that is not a bounded identifier never reaches the diagnostic buffer as it is.
            platform.Invoke("问卷.submit", new object[0]);
            Assert.AreEqual("extension.other", diagnostics.Snapshot().Last().OperationId);
            Assert.AreEqual("extension.问卷.submit", platform.Calls.Last().Operation);
        }

        [Test]
        public void The_old_ports_forward_to_the_platform_and_grant_only_what_the_server_granted()
        {
            var instant = new PlatformCalls((time, cancel) => System.Threading.Tasks.Task.CompletedTask);
            var channel = new SimulatedPlatform(instant);
            var orders = new SimulatedOrderBackend(channel);
            var flow = new PurchaseFlow(channel, orders, new MemoryPendingOrderStore(), instant, new PurchaseFlowOptions { QueryAttempts = 1 });
            var ports = new PlatformStandIns { Forward = new PlatformPortAdapter(channel, flow) };

            var login = ports.Login(null).Result;
            Assert.IsTrue(login.Succeeded);
            Assert.AreEqual("devtoken", ((LoginCredential)login.Data).Provider);
            // Nothing scripted: the channel grants nothing, so neither do the old ports.
            Assert.AreEqual(PlatformOutcome.Unavailable, ports.Pay("gem_60", null).Result.Outcome);
            Assert.AreEqual(PlatformOutcome.Unavailable, ports.Show(AdKind.RewardedVideo, "energy").Result.Outcome);

            channel.Script("payment.pay", SimulatedOutcome.Canceled(), SimulatedOutcome.Ok(), SimulatedOutcome.Ok().ThenNetwork(false));
            Assert.AreEqual(PlatformOutcome.Canceled, ports.Pay("gem_60", null).Result.Outcome);
            var bought = ports.Pay("gem_60", null).Result;
            Assert.IsTrue(bought.Succeeded);
            Assert.AreEqual(PurchaseState.Granted, ((PurchaseOutcome)bought.Data).State);
            // Paid, then cut off: not a success, and not lost either.
            var cut = ports.Pay("gem_60", null).Result;
            Assert.AreEqual(PlatformOutcome.Failed, cut.Outcome);
            Assert.AreEqual("pending", cut.Error);
            channel.Online = true;
            var again = (IReadOnlyList<PurchaseOutcome>)ports.Supplement().Result.Data;
            Assert.AreEqual(PurchaseState.Granted, again.Single().State);

            channel.Script("ads.show", SimulatedOutcome.Canceled(), SimulatedOutcome.Ok(), SimulatedOutcome.Failed(PlatformError.NoFill));
            Assert.AreEqual(PlatformOutcome.Canceled, ports.Show(AdKind.RewardedVideo, "energy").Result.Outcome);
            Assert.IsTrue(ports.Show(AdKind.Interstitial, "level").Result.Succeeded);
            Assert.AreEqual("NoFill", ports.Show(AdKind.RewardedVideo, "energy").Result.Error);
            Assert.IsTrue(ports.Share("come").Result.Succeeded);
            Assert.AreEqual(PlatformOutcome.Failed, ports.Share(7).Result.Outcome);
            ports.OnShareRequested(() => "invite");
            Assert.AreEqual("invite", channel.RequestMenuShare().Title);
            channel.Script("subscriptions.request", SimulatedOutcome.Ok());
            Assert.IsTrue(ports.RequestSubscription("daily").Result.Succeeded);

            // What the new interface does not have stays unavailable.
            foreach (var missing in new[] { ports.Logout(), ports.Bind("x"), ports.OpenUserCenter(), ports.Show(AdKind.Native, "feed"),
                                            ports.Schedule("id", "text", TimeSpan.FromHours(1)), ports.Cancel("id") })
                Assert.AreEqual(PlatformOutcome.Unavailable, missing.Result.Outcome);
            // A script for the old port comes first and leaves the platform alone.
            int calls = channel.Calls.Count;
            ports.Script("account.Login", PlatformResult.Failure("scripted"));
            Assert.AreEqual("scripted", ports.Login(null).Result.Error);
            Assert.AreEqual(calls, channel.Calls.Count);
            Assert.AreEqual(PlatformOutcome.Unavailable, new PlatformPortAdapter(channel).Pay("gem_60", null).Result.Outcome);
        }
    }
}
