using System;
using System.Linq;
using Grea.Foundation.Contracts;
using Grea.Game.Contracts;
using NUnit.Framework;

namespace Grea.Game.Tests
{
    public sealed class ContentRolloutTests
    {
        sealed class Memory : ISaveStore
        {
            string text;
            public string Read() => text;
            public void Write(string value) => text = value;
        }

        static ContentRollout New(KeyValueStore store, int build = 5) => new ContentRollout(store, build, "v1");
        static KeyValueStore Store() => new KeyValueStore(new Memory());
        static string Entry(string version, int first, string last, string more = "") =>
            "{\"version\":\"" + version + "\",\"minBuild\":" + first + ",\"maxBuild\":" + last + more + "}";
        static string Channel(string current, string candidate = "null") =>
            "{\"contract\":\"grea-content-channel/1\",\"current\":" + current + ",\"candidate\":" + candidate + "}";

        [Test]
        public void The_content_inside_the_app_is_used_until_the_channel_offers_another_one()
        {
            var rollout = New(Store());
            Assert.AreEqual("v1", rollout.Begin());
            Assert.IsNull(rollout.Choose(Channel(Entry("v1", 1, "null"))));
            Assert.AreEqual("v2", rollout.Choose(Channel(Entry("v2", 5, "null"))));
            rollout.Activate("v2");
            Assert.AreEqual("v2", rollout.Active);
            Assert.IsNull(rollout.Choose(Channel(Entry("v2", 5, "null"))));
        }

        [Test]
        public void A_version_for_another_app_or_an_unreadable_channel_changes_nothing()
        {
            var rollout = New(Store());
            foreach (var text in new[] { null, "", "<html>busy</html>", "{}", "[1]", "{\"contract\":\"grea-content-channel/1\"}", Channel("3"),
                                         Channel(Entry("v2", 6, "null")), Channel(Entry("v2", 1, "4")) })
                Assert.IsNull(rollout.Choose(text), text);
            Assert.AreEqual("v2", rollout.Choose(Channel(Entry("v2", 1, "5"))));
        }

        [Test]
        public void A_share_grows_without_losing_anybody_and_a_withdrawn_version_is_left()
        {
            var installs = Enumerable.Range(0, 400).Select(_ => New(Store())).ToArray();
            int Offered(int share) => installs.Count(r =>
            {
                string next = r.Choose(Channel(Entry("v1", 1, "null"), Entry("v2", 1, "null", ",\"share\":" + share)));
                if (next != null) r.Activate(next);
                return r.Active == "v2";
            });
            int tenth = Offered(1000);
            Assert.IsTrue(tenth > 15 && tenth < 70, "about a tenth of 400, not " + tenth);
            var first = installs.Where(r => r.Active == "v2").ToArray();
            int half = Offered(5000);
            Assert.IsTrue(half > 150 && half < 250, "about half of 400, not " + half);
            Assert.IsTrue(first.All(r => r.Active == "v2"));
            foreach (var r in installs)
            {
                string back = r.Choose(Channel(Entry("v1", 1, "null")));
                Assert.AreEqual(r.Active == "v2" ? "v1" : null, back);
                if (back != null) r.Activate(back);
                Assert.AreEqual("v1", r.Active);
            }
        }

        [Test]
        public void Installs_fall_where_the_publishing_tool_says()
        {
            // The same pairs are checked against grea build content-rollout in tests/features/test_release_content.py.
            Assert.AreEqual(6750, ContentRollout.Bucket("v2", "00000000000000000000000000000000"));
            Assert.AreEqual(3605, ContentRollout.Bucket("2026.12.20-1", "a"));
        }

        [Test]
        public void A_version_that_never_becomes_playable_is_given_up_for_the_last_good_one()
        {
            var store = Store();
            New(store).Activate("v2");
            Assert.AreEqual("v2", New(store).Begin());
            New(store).Confirm();
            New(store).Activate("v3");
            for (int i = 0; i < 3; i++) Assert.AreEqual("v3", New(store).Begin());
            var rollout = New(store);
            Assert.AreEqual("v2", rollout.Begin());
            Assert.AreEqual("v3", rollout.Rejected);
            Assert.IsNull(rollout.Choose(Channel(Entry("v3", 1, "null"))), "not offered to this install again");
            Assert.AreEqual("v4", rollout.Choose(Channel(Entry("v4", 1, "null"))));
        }

        [Test]
        public void A_version_that_worked_survives_interrupted_starts()
        {
            var store = Store();
            New(store).Activate("v2");
            New(store).Begin();
            New(store).Confirm();
            for (int i = 0; i < 10; i++) Assert.AreEqual("v2", New(store).Begin());
        }

        [Test]
        public void An_unconfirmed_version_is_not_kept_as_the_way_back()
        {
            var store = Store();
            New(store).Activate("v2");
            New(store).Activate("v3");
            for (int i = 0; i < 3; i++) New(store).Begin();
            Assert.AreEqual("v1", New(store).Begin());
        }

        [Test]
        public void A_new_app_starts_with_its_own_content()
        {
            var store = Store();
            var old = New(store);
            string install = old.InstallId;
            old.Activate("v2");
            old.Confirm();
            var rollout = new ContentRollout(store, 6, "v5");
            Assert.AreEqual("v5", rollout.Begin());
            Assert.AreEqual(install, rollout.InstallId);
        }
    }
}
