using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Threading.Tasks;
using Ferry.Cloud.V1;
using Ferry.Gameplay;
using Ferry.Player;
using Ferry.Services;
using Google.Protobuf;
using Google.Protobuf.WellKnownTypes;
using Grea.Foundation.Contracts;
using Grea.Game.Contracts;
using Grea.Game.Platform;
using Grea.ServerClient;
using UnityEngine;
using S = Grea.Server.V1;

namespace Ferry.Cloud
{
    // Keeps the save on this device and the one on the server together. The server counts its saves; this device notes the number it last agreed on and a
    // mark of the save it then had. Where only one side moved on, the other follows. Where both did, the player chooses, and the save that is not chosen
    // stays on this device as a backup.
    public sealed class CloudAccount : ICloud
    {
        readonly GameSession session; readonly IPlatform platform; readonly IClock clock; readonly KeyValueStore notes; readonly ISaveStore backup; readonly Func<bool> online; readonly GreaClient client;
        bool working, exists; ulong theirs;     // exists: the server has this player.

        public CloudState State { get; private set; }
        public SaveSummary Here { get; private set; }
        public SaveSummary There { get; private set; }
        public event Action Changed;

        public bool Enabled => Note("enabled") == "1";
        public string Name => Note("name") ?? "";
        public long LastSync => long.TryParse(Note("time"), out long time) ? time : 0;
        public IOrders Orders { get; }

        // online: whether there is a network at all; a test can take it away.
        public CloudAccount(string url, GameSession session, IPlatform platform, SimulatedPlatform simulated, IClock clock, KeyValueStore notes, ISaveStore backup)
        {
            this.session = session; this.platform = platform; this.clock = clock; this.notes = notes; this.backup = backup; online = () => simulated.Online;
            client = new GreaClient(url, new[] { FerryReflection.Descriptor });
            Orders = new CloudOrders(this, simulated);
            State = Enabled ? CloudState.Offline : CloudState.Off;
        }

        string Note(string key) => notes.GetItem("cloud." + key);
        void Note(string key, string value) { if (value == null) notes.RemoveItem("cloud." + key); else notes.SetItem("cloud." + key, value); }
        void Set(CloudState state) { State = state; Changed?.Invoke(); }
        static string Mark(string save) => Hash128.Compute(save).ToString();
        string Save => PlayerStore.Text(session.State);
        // Nobody has played here yet, so there is nothing to lose.
        bool Fresh => session.State.battles == 0 && session.State.receipts.Count == 0;

        public async Task Enable() { Note("enabled", "1"); await Sync(); }
        public void Disable() { Note("enabled", null); client.AccessToken = null; Set(CloudState.Off); }

        public Task Sync() => Enabled && State != CloudState.Choice ? Work(Agree) : Task.CompletedTask;

        // ---- the two saves ----

        async Task Agree()
        {
            await Resend();
            for (int attempt = 0; attempt < 3; attempt++)
            {
                var cloud = await Read<CloudSave>("summary"); string save = Save; bool changed = Mark(save) != Note("mark");
                if (cloud.Number == 0 || cloud.Number == Known)
                {
                    if (cloud.Number > 0 && !changed || await Upload(save, cloud.Number)) return;
                }
                else if (!changed || Fresh) { if (await Adopt()) return; }
                else { theirs = cloud.Number; Here = SaveSummary.Of(session.State, clock.Now); There = Summary(cloud.Summary); State = CloudState.Choice; return; }
            }
            throw new IOException("The save on the server keeps changing");
        }

        public Task Choose(bool cloud) => State != CloudState.Choice ? Task.CompletedTask : Work(async () =>
        {
            if (cloud) { if (!await Adopt()) throw new IOException("The save changed meanwhile"); return; }
            backup.Write((await Read<CloudSave>("save")).Save);
            if (!await Upload(Save, theirs)) await Agree();         // Yet another device was faster: compare again.
        });

        ulong Known => ulong.TryParse(Note("number"), out ulong number) ? number : 0;
        void Agreed(ulong number, string save) { Note("number", number.ToString()); Note("mark", Mark(save)); }

        // Takes the save of the server. False: the player did something meanwhile.
        async Task<bool> Adopt()
        {
            string before = Save; var cloud = await Read<CloudSave>("save"); var state = PlayerStore.Parse(cloud.Save);
            if (state.version > PlayerState.CurrentVersion) throw new InvalidOperationException("The save on the server is from a newer version of the game");
            if (Save != before) return false;
            if (!Fresh) backup.Write(before);
            session.Replace(state); Agreed(cloud.Number, Save);
            return true;
        }

        // False: the server has another save by now. What is sent is noted before, so that a lost answer does not look like somebody else's save later.
        async Task<bool> Upload(string save, ulong number)
        {
            var sum = SaveSummary.Of(session.State, clock.Now);
            var upload = new Upload { Save = save, Base = number, Summary = new Summary { Levels = sum.Levels, Stars = sum.Stars, Endless = sum.Endless, Pearls = sum.Pearls, Saved = sum.Saved } };
            Note("sent", GreaClient.NewId() + " " + Convert.ToBase64String(upload.ToByteArray()));
            return await Resend();
        }

        async Task<bool> Resend()
        {
            var sent = Note("sent")?.Split(' '); if (sent == null) return false;
            var upload = V1.Upload.Parser.ParseFrom(Convert.FromBase64String(sent[1]));
            var result = await client.ExecuteAsync(Player, new S.Command { OperationId = sent[0], Kind = "save.upload", ConfigVersion = client.ConfigVersion, Payload = Any.Pack(upload) });
            if (result.Code == "CONFIG_MISMATCH") { client.AccessToken = null; throw new IOException("The server has a new configuration"); }
            Note("sent", null);
            if (result.Code == "SAVE_CONFLICT") return false;
            if (result.Outcome != S.Outcome.Committed) throw new InvalidOperationException("The server refused the save: " + result.Code);
            exists = true; Agreed(result.Result.Unpack<Uploaded>().Number, upload.Save);
            return true;
        }

        // ---- the server ----

        string Player => Note("player");

        // One piece of work at a time, with a login before it and a state after it, whatever happens.
        async Task Work(Func<Task> work)
        {
            if (working) return;
            working = true; var before = State; Set(CloudState.Syncing);
            try
            {
                if (!online()) { Set(before == CloudState.Choice ? before : CloudState.Offline); return; }
                try { await SignIn(); await work(); }
                catch (GreaCallException expired) when (expired.Code == "UNAUTHENTICATED" && client.AccessToken != null) { client.AccessToken = null; await SignIn(); await work(); }
                if (State == CloudState.Choice) { Set(CloudState.Choice); return; }
                Note("time", clock.Now.ToString()); Here = There = null; Set(Enabled ? CloudState.Synced : CloudState.Off);
            }
            catch (Exception error)
            {
                bool away = Away(error); Debug.LogWarning("Cloud: " + error.GetType().Name + ": " + error.Message);
                Set(!Enabled ? CloudState.Off : before == CloudState.Choice ? before : away ? CloudState.Offline : CloudState.Refused);
            }
            finally { working = false; }
        }

        // The server cannot be reached now; everything else is a refusal.
        static bool Away(Exception error) => error is HttpRequestException || error is IOException || error is OperationCanceledException || error is GreaCallException call && (call.Retryable || call.OutcomeUnknown || call.HttpStatus >= 502 && call.HttpStatus <= 504);

        async Task SignIn()
        {
            if (client.AccessToken != null) return;
            var login = await platform.Login.LoginAsync();
            if (!login.IsOk) throw login.Error == PlatformError.Network || login.Error == PlatformError.TimedOut ? new IOException("No login: " + login) : (Exception)new InvalidOperationException("No login: " + login);
            var reply = await client.SignInAsync(login.Value.Provider, login.Value.Credential, login.Value.Account);
            // A player gets an id with the first save. It is noted before it is sent: a repeated call must not make a second player.
            string player = reply.PlayerId.Length > 0 ? reply.PlayerId : Note("account") == reply.AccountId && Player != null ? Player : GreaClient.NewId();
            if (Note("account") != reply.AccountId || Player != player) { Note("number", null); Note("mark", null); Note("sent", null); Note("account", reply.AccountId); Note("player", player); }
            Note("name", DisplayName(player)); exists = reply.PlayerId.Length > 0;
        }

        // As the server names the player in the ranking.
        static string DisplayName(string player)
        {
            using (var sha = System.Security.Cryptography.SHA256.Create())
            {
                var hash = sha.ComputeHash(System.Text.Encoding.UTF8.GetBytes("name:" + player));
                return (((uint)hash[0] << 24 | (uint)hash[1] << 16 | (uint)hash[2] << 8 | hash[3]) % 10000).ToString("0000");
            }
        }

        async Task<T> Read<T>(string view, IMessage query = null) where T : IMessage<T>, new()
        {
            if (!exists) return new T();     // Nothing was uploaded yet; the server refuses questions about a player it does not know.
            var reply = await client.ReadAsync(Player, view, query);
            return reply.View == null ? new T() : reply.View.Unpack<T>();
        }

        static SaveSummary Summary(Summary one) => new SaveSummary { Levels = one.Levels, Stars = one.Stars, Pearls = one.Pearls, Endless = one.Endless, Saved = one.Saved };

        public async Task<(IReadOnlyList<RankRow> best, RankRow mine)> Ranking()
        {
            if (!online()) throw new IOException("No network");
            await Sync();       // The result of a moment ago belongs into it.
            var list = await Read<Ranking>("ranking", new RankRequest { Most = 50 });
            RankRow Row(Place one) => one == null ? null : new RankRow { Place = one.Place_, Name = one.Name, Waves = one.Waves, Mine = one.Mine };
            return (list.Places.Select(Row).ToArray(), Row(list.Mine));
        }

        // The server's orders. They pass through the simulated platform, so that a test can lose an answer or cut the network.
        sealed class CloudOrders : IOrders
        {
            readonly CloudAccount account;
            public CloudOrders(CloudAccount account, SimulatedPlatform simulated) { this.account = account; Backend = new ScriptedOrderBackend(simulated, new GreaOrderBackend(account.client, () => account.Player)); }
            public IOrderBackend Backend { get; }

            public async Task<IReadOnlyList<OrderView>> Granted()
            {
                if (!account.online() || account.client.AccessToken == null) return Array.Empty<OrderView>();
                try { return (await account.Read<Purchases>("purchases")).Purchases_.Select(one => new OrderView(one.Order, one.Product, OrderStatus.Granted, 0, null)).ToArray(); }
                catch (Exception error) when (Away(error) || error is GreaCallException) { return Array.Empty<OrderView>(); }
            }
        }
    }
}
