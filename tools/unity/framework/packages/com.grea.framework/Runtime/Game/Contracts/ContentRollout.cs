using System;
using System.Collections.Generic;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;

namespace Grea.Game.Contracts
{
    // Decides which version of the downloadable content this install uses. It downloads nothing: the resource system
    // (YooAsset) loads the version named here, and the channel file comes from the content server.
    //
    //   var rollout = new ContentRollout(store, build, "1.2.0");
    //   string version = rollout.Begin();              // once per start, before any content is loaded
    //   string next = rollout.Choose(channelJson);     // null: nothing to change. Failed to fetch it? Go on with version.
    //   if (next != null) { ... load its manifest and download its files ...; rollout.Activate(next); }
    //   rollout.Confirm();                             // once the game is playable
    //
    // A version that was activated but never confirmed for several starts is given up for the last one that worked,
    // so content that breaks the start cannot lock a player out.
    public sealed class ContentRollout
    {
        const int Whole = 10000; // Shares are hundredths of a percent.
        readonly KeyValueStore store;
        readonly string prefix, builtin;
        readonly int build, tries;

        // build: the app's build number (versionCode or CFBundleVersion). builtin: the content version inside the app.
        public ContentRollout(KeyValueStore store, int build, string builtin, string prefix = "grea.content.", int tries = 3)
        {
            this.store = store ?? throw new ArgumentNullException(nameof(store));
            if (build < 1) throw new ArgumentOutOfRangeException(nameof(build));
            if (string.IsNullOrEmpty(builtin)) throw new ArgumentException("The version inside the app is needed", nameof(builtin));
            if (tries < 1) throw new ArgumentOutOfRangeException(nameof(tries));
            this.build = build; this.builtin = builtin; this.prefix = prefix ?? ""; this.tries = tries;
            // Another app brings its own content and its own code: what the old one had chosen no longer fits.
            string known = build.ToString(CultureInfo.InvariantCulture);
            if (Read("build") == known) return;
            foreach (var key in new[] { "active", "previous", "starts", "confirmed", "rejected" }) store.RemoveItem(this.prefix + key);
            Write("build", known);
        }

        public string Active => Read("active") ?? builtin;

        // The version that broke the start on this install, or null.
        public string Rejected => Read("rejected");

        // Random, made once and kept on this install only. It decides who belongs to a share and identifies nobody.
        public string InstallId
        {
            get
            {
                string id = Read("install");
                if (id == null) Write("install", id = Guid.NewGuid().ToString("N"));
                return id;
            }
        }

        // The version to start with.
        public string Begin()
        {
            string active = Active;
            // A version that worked once is not given up because somebody closes the game while it loads.
            if (active == builtin || Read("confirmed") == active) return active;
            int starts = int.TryParse(Read("starts"), NumberStyles.None, CultureInfo.InvariantCulture, out int count) ? count : 0;
            if (starts < tries)
            {
                Write("starts", (starts + 1).ToString(CultureInfo.InvariantCulture));
                return active;
            }
            Write("rejected", active);
            Use(Read("previous") ?? builtin);
            return Active;
        }

        // The version the channel hands to this install when it differs from the active one, or null. A file that cannot be
        // read changes nothing: the player goes on with what is installed.
        public string Choose(string channel)
        {
            JsonObject state;
            try { state = Json.Parse(channel ?? "") as JsonObject; }
            catch (FormatException) { return null; }
            if (state == null || state["contract"] as string != "grea-content-channel/1") return null;
            foreach (var name in new[] { "candidate", "current" })
            {
                if (!(state[name] is JsonObject entry) || !(entry["version"] is string version) || !Fits(entry) || version == Rejected) continue;
                if (name == "candidate" && !(entry["share"] is double share && Bucket(version, InstallId) < share)) continue;
                return version == Active ? null : version;
            }
            return null;
        }

        // All files of the version are on the device. It is used from now on, also without a network.
        public void Activate(string version)
        {
            if (string.IsNullOrEmpty(version)) throw new ArgumentException("A version is needed", nameof(version));
            string before = Active;
            if (version == before) return;
            // Only a version that worked is worth going back to.
            if (before == builtin || Read("confirmed") == before) Write("previous", before);
            Use(version);
        }

        // The game reached a playable state with the active version.
        public void Confirm()
        {
            Write("confirmed", Active);
            store.RemoveItem(prefix + "starts");
        }

        // Where an install stands between 0 and 9999 for one version, as grea build content-rollout defines it.
        public static int Bucket(string version, string install)
        {
            using (var sha = SHA256.Create())
            {
                var hash = sha.ComputeHash(Encoding.UTF8.GetBytes(version + ":" + install));
                return (int)(((uint)hash[0] << 24 | (uint)hash[1] << 16 | (uint)hash[2] << 8 | hash[3]) % Whole);
            }
        }

        bool Fits(JsonObject entry) =>
            entry["minBuild"] is double first && first <= build && (entry["maxBuild"] == null || entry["maxBuild"] is double last && build <= last);

        void Use(string version)
        {
            store.RemoveItem(prefix + "starts");
            if (version == builtin) store.RemoveItem(prefix + "active");
            else Write("active", version);
        }

        string Read(string key) => store.GetItem(prefix + key);

        void Write(string key, string value) => store.SetItem(prefix + key, value);
    }
}
