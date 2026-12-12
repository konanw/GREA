using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using Grea.Foundation.Contracts;
using Grea.Game.Contracts;
using NUnit.Framework;

namespace Grea.Game.Tests
{
    public sealed class GameContractsTests
    {
        sealed class Named : IEventContext
        {
            public Named(string name, string node) { EventContextName = name; EventNodeId = node; }
            public string EventContextName { get; }
            public string EventNodeId { get; }
        }

        [Test]
        public void Events_run_in_context_then_node_order_once_per_pair_and_isolate_failures()
        {
            var bus = new EventBus();
            var calls = new List<string>();
            Action<object> b = p => calls.Add("b:" + p), a = p => calls.Add("a:" + p), n2 = p => calls.Add("n2"), n1 = p => calls.Add("n1");
            bus.On("tick", b, new Named("B", null));
            bus.On("tick", a, new Named("A", null));
            var same = new Named("C", "2");
            bus.On("tick", n2, same);
            bus.On("tick", n2, same);
            bus.On("tick", n1, new Named("C", "1"));
            Assert.AreEqual(4, bus.CountOf("tick"));
            bus.Emit("tick", 7);
            // Context names order subscribers; those with a node follow, by node id.
            CollectionAssert.AreEqual(new[] { "a:7", "b:7", "n1", "n2" }, calls);

            calls.Clear();
            bus.Off("tick", a, null);
            Assert.AreEqual(4, bus.CountOf("tick"), "another context's subscription stays");
            bus.OffByContext(same);
            Assert.AreEqual(3, bus.CountOf("tick"));

            int failures = 0;
            bus.On("boom", _ => throw new InvalidOperationException("x"));
            bus.On("boom", _ => calls.Add("after"));
            Assert.Throws<InvalidOperationException>(() => bus.Emit("boom"));
            bus.Failed = (error, index, subscriber) => failures++;
            calls.Clear();
            bus.Emit("boom");
            Assert.AreEqual(1, failures);
            CollectionAssert.AreEqual(new[] { "after" }, calls);
        }

        [Test]
        public void Once_leaves_before_it_runs_and_emits_run_a_snapshot()
        {
            var bus = new EventBus();
            int once = 0, late = 0;
            bus.Once("go", _ => { once++; bus.Emit("go"); });
            bus.On("go", _ => bus.On("go", __ => late++, "late"));
            bus.Emit("go");
            Assert.AreEqual(1, once);
            Assert.AreEqual(0, late, "a subscriber added during an emit waits for the next one");
            bus.Emit("go");
            Assert.AreEqual(1, once);
            Assert.AreEqual(1, late);
            bus.Unsubscribe("go", null, null);
            Assert.AreEqual(0, bus.CountOf("go"));
        }

        [Test]
        public void Timers_wait_a_frame_then_fire_by_delay_interval_and_repeat()
        {
            var timers = new Timers<object>();
            var owner = new object();
            var fired = new List<string>();
            timers.Schedule(owner, "r", e => fired.Add("r"), 1, repeat: 1, delay: 0.5);
            timers.Once(owner, "o", e => fired.Add("o"), 2);
            timers.Advance(10);
            Assert.AreEqual(0, fired.Count, "the first Advance only starts the timers");
            timers.Advance(0.5);
            CollectionAssert.AreEqual(new[] { "r" }, fired);
            timers.Advance(1);
            CollectionAssert.AreEqual(new[] { "r", "r" }, fired);
            Assert.IsFalse(timers.Has(owner, "r"), "one repeat after the first firing");
            timers.Advance(0.5);
            CollectionAssert.AreEqual(new[] { "r", "r", "o" }, fired);
            Assert.AreEqual(0, timers.Count);

            timers.Schedule(owner, "x", e => throw new InvalidOperationException(), 0);
            timers.Schedule(owner, "y", e => fired.Add("y"), 0);
            timers.Advance(0);
            var errors = new List<Exception>();
            timers.Advance(0, o => true, (o, e) => errors.Add(e));
            Assert.AreEqual(1, errors.Count);
            Assert.AreEqual("y", fired[fired.Count - 1]);
            timers.Advance(0, o => false);
            Assert.AreEqual(1, errors.Count, "disabled owners do not advance");
            timers.Cancel(owner);
            Assert.AreEqual(0, timers.Count);
        }

        sealed class Host : ITaskQueueHost
        {
            public long Now { get; set; }
            public readonly Queue<Action> Jobs = new Queue<Action>();
            public readonly List<string> Log = new List<string>();
            public void Enqueue(Action job) => Jobs.Enqueue(job);
            public void Unhandled(Exception error) => Log.Add("unhandled:" + error.Message);
            public void Blocked(IQueuedTask current, long runningMs, IQueuedTask top) => Log.Add("blocked:" + current.Name + ">" + top.Name + "@" + runningMs);
            public void Drain() { while (Jobs.Count > 0) Jobs.Dequeue()(); }
        }

        sealed class Job : IQueuedTask
        {
            public Job(string name, double priority) { Name = name; Priority = priority; }
            public string Name { get; }
            public double Priority { get; }
            public bool Ready = true, Aborted;
            public bool IsAborted => Aborted;
            public TaskCompletionSource<bool> Done = new TaskCompletionSource<bool>();
            public int Updates;
            public bool Check() => Ready;
            public void OnUpdate() => Updates++;
            public Task Execute() => Done.Task;
        }

        [Test]
        public void Task_queue_runs_the_highest_ready_task_one_at_a_time()
        {
            var host = new Host();
            var queue = new TaskQueue(host);
            var first = new Job("first", 1);
            queue.Add(first);
            Assert.AreSame(first, queue.Current);
            var low = new Job("low", 1);
            var high = new Job("high", 5) { Ready = false };
            var gone = new Job("gone", 9) { Aborted = true };
            queue.Add(low); queue.Add(high); queue.Add(gone);
            Assert.IsTrue(queue.Has("high"));
            first.Done.SetResult(true);
            host.Drain();
            Assert.AreSame(low, queue.Current, "the ready task wins; an aborted one leaves");
            Assert.IsFalse(queue.Has("gone"));
            high.Ready = true;
            host.Now = 1000;
            queue.Update();
            host.Now = 40000;
            queue.Update();
            Assert.AreEqual(2, low.Updates);
            CollectionAssert.AreEqual(new[] { "blocked:low>high@40000" }, host.Log);
            low.Done.SetException(new InvalidOperationException("bad"));
            host.Drain();
            Assert.AreEqual("unhandled:bad", host.Log[1]);
            Assert.AreSame(high, queue.Current);
            high.Done.SetResult(true);
            host.Drain();
            Assert.IsNull(queue.Current);
            Assert.IsFalse(queue.IsRunning);
        }

        sealed class Memory : ISaveStore
        {
            public string Text;
            public int Writes;
            public string Read() => Text;
            public void Write(string value) { Text = value; Writes++; }
        }

        [Test]
        public void Key_value_store_keeps_strings_in_order_and_writes_only_changes()
        {
            var memory = new Memory();
            var store = new KeyValueStore(memory);
            Assert.IsNull(store.GetItem("missing"));
            store.SetItem("b", "1");
            store.SetItem("a", "quote \" slash \\ line\n\u0001");
            store.SetItem("b", "1");
            Assert.AreEqual(2, memory.Writes, "an unchanged value writes nothing");
            var reopened = new KeyValueStore(memory);
            Assert.AreEqual(2, reopened.Length);
            Assert.AreEqual("b", reopened.Key(0));
            Assert.AreEqual("quote \" slash \\ line\n\u0001", reopened.GetItem("a"));
            reopened.RemoveItem("b");
            reopened.RemoveItem("b");
            Assert.AreEqual(3, memory.Writes);
            reopened.Clear();
            Assert.AreEqual("{}", memory.Text);
            Assert.Throws<FormatException>(() => new KeyValueStore(new Memory { Text = "{\"a\":1}" }));
            Assert.Throws<ArgumentNullException>(() => store.SetItem("k", null));
        }

        sealed class SharedMemory : ISharedSaveStore
        {
            public string Text;
            public int Writes, Locks, Held;
            public string Read() { Assert.IsTrue(Held > 0, "read under the lock"); return Text; }
            public void Write(string value) { Assert.IsTrue(Held > 0, "write under the lock"); Text = value; Writes++; }
            public IDisposable Lock() { Locks++; Held++; return new Release(this); }
            sealed class Release : IDisposable { readonly SharedMemory owner; public Release(SharedMemory o) { owner = o; } public void Dispose() => owner.Held--; }
        }

        [Test]
        public void Key_value_store_keeps_lone_surrogates_and_writes_valid_utf8()
        {
            var memory = new Memory();
            var store = new KeyValueStore(memory);
            string lone = "a\uD800b\uDC00", pair = "😀";
            store.SetItem(lone, pair + lone);
            Assert.IsTrue(memory.Text.Contains("\\ud800") && memory.Text.Contains(pair), memory.Text);
            new System.Text.UTF8Encoding(false, true).GetBytes(memory.Text);
            Assert.AreEqual(pair + lone, new KeyValueStore(memory).GetItem(lone));
        }

        [Test]
        public void Key_value_store_on_a_shared_store_reads_again_under_the_lock_for_each_operation()
        {
            var shared = new SharedMemory();
            var first = new KeyValueStore(shared);
            var second = new KeyValueStore(shared);
            first.SetItem("a", "1");
            Assert.AreEqual("1", second.GetItem("a"), "the other store's write is seen");
            second.SetItem("b", "2");
            first.SetItem("c", "3");
            CollectionAssert.AreEqual(new[] { "a", "b", "c" }, second.Keys);
            Assert.AreEqual(3, first.Length);
            Assert.AreEqual(0, shared.Held);
        }

        [Test]
        public void Key_value_store_imports_earlier_rows_once_in_one_write_while_empty()
        {
            var memory = new Memory();
            var store = new KeyValueStore(memory);
            var rows = new[] { new KeyValuePair<string, string>("z", "1"), new KeyValuePair<string, string>("a", "2"), new KeyValuePair<string, string>("z", "3") };
            Assert.IsTrue(store.ImportIfEmpty(rows));
            Assert.AreEqual(1, memory.Writes);
            CollectionAssert.AreEqual(new[] { "z", "a" }, store.Keys);
            Assert.AreEqual("3", store.GetItem("z"));
            Assert.IsFalse(store.ImportIfEmpty(new[] { new KeyValuePair<string, string>("q", "9") }));
            Assert.IsNull(store.GetItem("q"));
            Assert.AreEqual(1, memory.Writes);
            Assert.IsTrue(new KeyValueStore(new Memory()).ImportIfEmpty(new KeyValuePair<string, string>[0]), "an empty earlier store imports nothing");
            Assert.Throws<ArgumentException>(() => new KeyValueStore(new Memory()).ImportIfEmpty(new[] { new KeyValuePair<string, string>("k", null) }));
        }

        sealed class FakeOutput : IAudioOutput
        {
            public int Frame { get; set; }
            public readonly List<FakeVoice> Started = new List<FakeVoice>();
            public IAudioVoice Start(object clip, bool loop, float volume)
            {
                var voice = new FakeVoice { Clip = clip, Loop = loop, Volume = volume, IsPlaying = true };
                Started.Add(voice);
                return voice;
            }
        }

        sealed class FakeVoice : IAudioVoice
        {
            public bool Alive { get; set; } = true;
            public object Clip { get; set; }
            public bool Loop { get; set; }
            public float Volume { get; set; }
            public bool IsPlaying { get; set; }
            public double Time { get; set; }
            public double Duration => 10;
            public bool Released;
            public void Seek(double seconds) => Time = seconds;
            public void Pause() => IsPlaying = false;
            public void Resume() => IsPlaying = true;
            public void Release() { Released = true; Alive = false; IsPlaying = false; }
        }

        [Test]
        public void Audio_voices_keep_ids_states_and_the_instance_limit_per_clip()
        {
            var output = new FakeOutput();
            var audio = new AudioVoices(output) { MaxInstances = 2 };
            Assert.AreEqual(AudioVoices.None, audio.Play(null, false, 1), "no clip, no voice");
            int a = audio.Play("hit", false, 2f), b = audio.Play("hit", false, float.NaN);
            Assert.AreEqual(1, a);
            Assert.AreEqual(1f, output.Started[0].Volume, "volume is clamped; NaN is full volume");
            Assert.AreEqual(1f, output.Started[1].Volume);
            int c = audio.Play("hit", true, 0.5f);
            Assert.IsTrue(output.Started[0].Released, "the oldest voice of a clip stops for the newest");
            Assert.AreEqual(AudioVoiceState.Error, audio.State(a));
            Assert.AreEqual(AudioVoiceState.Playing, audio.State(c));
            output.Started[2].IsPlaying = false;
            Assert.AreEqual(AudioVoiceState.Initializing, audio.State(c), "a voice just started that is not playing yet");
            output.Frame = 2;
            Assert.AreEqual(AudioVoiceState.Stopped, audio.State(c));
            var finished = new List<int>();
            audio.SetFinish(c, "done");
            audio.Advance((id, finish) => { Assert.AreEqual("done", finish); finished.Add(id); });
            CollectionAssert.AreEqual(new[] { c }, finished);
            Assert.AreEqual(1, audio.Count);
            Assert.AreEqual(1, new AudioVoices(new FakeOutput()) { MaxInstances = 0 }.MaxInstances, "at least one voice per clip");
        }

        [Test]
        public void Audio_voices_pause_resume_and_stop_by_channel()
        {
            var output = new FakeOutput();
            var audio = new AudioVoices(output);
            int music = audio.PlayMusic("theme", true), e1 = audio.PlayEffect("a", false), e2 = audio.PlayEffect("b", false);
            Assert.AreEqual(music, audio.Music);
            audio.PauseAllEffects();
            Assert.AreEqual(AudioVoiceState.Playing, audio.State(music));
            Assert.AreEqual(AudioVoiceState.Paused, audio.State(e1));
            audio.StopAllEffects();
            Assert.AreEqual(AudioVoiceState.Paused, audio.State(e2), "a paused effect waits for its resume");
            audio.ResumeAllEffects();
            Assert.AreEqual(AudioVoiceState.Playing, audio.State(e1));
            audio.PauseAll();
            audio.Pause(music);
            audio.ResumeAll();
            Assert.AreEqual(AudioVoiceState.Playing, audio.State(music));
            audio.SetEffectsVolume(0.25f);
            audio.SetMusicVolume(-1f);
            Assert.AreEqual(0f, output.Started[0].Volume);
            Assert.AreEqual(0.25f, output.Started[1].Volume);
            int next = audio.PlayMusic("other", false);
            Assert.IsTrue(output.Started[0].Released, "new music stops the old");
            Assert.AreEqual(0f, output.Started[3].Volume, "music plays at the music volume");
            audio.StopClip("a");
            Assert.AreEqual(AudioVoiceState.Error, audio.State(e1));
            output.Frame = 5;
            output.Started[2].IsPlaying = false;
            var finished = new List<int>();
            audio.StopAll();
            audio.Advance((id, finish) => finished.Add(id));
            Assert.AreEqual(0, finished.Count, "stopping is not finishing");
            Assert.AreEqual(0, audio.Count);
            Assert.IsFalse(audio.Stop(next));
        }

        sealed class FakeContent : IContentSource
        {
            public readonly List<string> Loads = new List<string>(), Releases = new List<string>();
            public readonly HashSet<string> Missing = new HashSet<string>();
            public Handle Last;
            public IContentHandle Load(string key, Type type)
            {
                if (Missing.Contains(key)) return null;
                Loads.Add(key);
                return Last = new Handle(this, key);
            }
            public sealed class Handle : IContentHandle
            {
                readonly FakeContent owner; readonly string key;
                public Handle(FakeContent owner, string key) { this.owner = owner; this.key = key; }
                public object Asset => "asset:" + key;
                public bool Alive { get; set; } = true;
                public void Release() { owner.Releases.Add(key); Alive = false; }
            }
        }

        [Test]
        public void Asset_leases_load_once_and_keep_idle_assets_for_the_session_by_default()
        {
            var content = new FakeContent();
            var leases = new AssetLeases(content);
            Assert.AreEqual("asset:a", leases.Load("a", typeof(object)));
            Assert.AreEqual("asset:a", leases.Load("a", typeof(object)));
            CollectionAssert.AreEqual(new[] { "a" }, content.Loads);
            content.Missing.Add("none");
            Assert.IsNull(leases.Load("none", typeof(object)));
            leases.Acquire("a");
            leases.Return("a");
            leases.NoteUse("a");
            leases.Advance();
            CollectionAssert.AreEqual(new[] { "a" }, leases.Idle());
            Assert.AreEqual(0, content.Releases.Count, "kept for the session");
            leases.NoteUse("a");
            Assert.AreEqual(2, leases.IdleUses, "a use after every holder returned it");
            leases.Acquire("a");
            Assert.AreEqual(0, leases.Idle().Count);
            leases.Return("a"); leases.Return("a");
            Assert.AreEqual(1, leases.ExtraReturns);
            Assert.Throws<KeyNotFoundException>(() => leases.Acquire("unloaded"));
        }

        [Test]
        public void Asset_leases_release_at_zero_after_the_frame_and_carry_dependencies()
        {
            var content = new FakeContent();
            var leases = new AssetLeases(content, AssetRetention.ReleaseAtZero);
            foreach (var key in new[] { "prefab", "texture", "shared", "pinned" }) leases.Load(key, typeof(object));
            leases.SetDependencies("prefab", new[] { "texture", "shared", "pinned", "prefab", "unloaded" });
            leases.Pin("pinned");
            leases.Acquire("shared");
            leases.Acquire("prefab");
            Assert.AreEqual(1, leases.Count("texture"));
            Assert.AreEqual(2, leases.Count("shared"));
            leases.Return("prefab");
            leases.Acquire("prefab");
            leases.Advance();
            Assert.AreEqual(0, content.Releases.Count, "taken again within the frame");
            leases.Return("prefab");
            leases.Advance();
            CollectionAssert.AreEqual(new[] { "prefab", "texture" }, content.Releases, "the owner, then what only it held");
            Assert.IsTrue(leases.IsLoaded("shared") && leases.IsLoaded("pinned"));
            CollectionAssert.AreEqual(new[] { "pinned" }, leases.Idle());
            Assert.AreEqual(2, leases.Released);
            Assert.AreEqual("asset:prefab", leases.Load("prefab", typeof(object)), "a released asset loads again");
            Assert.AreEqual(2, content.Loads.FindAll(k => k == "prefab").Count);
        }

        [Test]
        public void Asset_leases_reload_what_the_engine_dropped_and_survive_dependency_loops()
        {
            var content = new FakeContent();
            var leases = new AssetLeases(content, AssetRetention.ReleaseAtZero);
            leases.Load("a", typeof(object));
            leases.Load("b", typeof(object));
            leases.SetDependencies("a", new[] { "b" });
            leases.SetDependencies("b", new[] { "a" });
            leases.Acquire("a");
            leases.Return("a");
            leases.Advance();
            Assert.IsTrue(leases.IsLoaded("a"), "a loop holds itself: the assets stay rather than recurse");
            leases.Clear();
            Assert.AreEqual(0, leases.Loaded);
            leases.Load("c", typeof(object));
            content.Last.Alive = false;
            leases.Load("c", typeof(object));
            Assert.AreEqual(2, content.Loads.FindAll(k => k == "c").Count, "an asset the engine dropped loads again");
            var catalog = new ContentCatalog(new[] {
                new ContentGroup { Name = "main", Items = new[] { new ContentItem { Id = "1", Address = "ui/icon", Type = "sprite", Location = "Assets/icon.png" },
                                                                   new ContentItem { Id = "2", RedirectGroup = "shared" } } },
                new ContentGroup { Name = "shared", Items = new[] { new ContentItem { Id = "2", Location = "Assets/shared.png" },
                                                                     new ContentItem { Id = "3", RedirectGroup = "loop" } } },
                new ContentGroup { Name = "loop", Items = new[] { new ContentItem { Id = "3", RedirectGroup = "shared" } } },
            });
            Assert.AreEqual("Assets/shared.png", catalog.Find("main", "2").Location, "a redirect leads to the group that holds it");
            Assert.AreEqual("shared", catalog.Find("main", "2").Group);
            Assert.IsNull(catalog.Find("shared", "3"), "a redirect loop ends");
            Assert.AreEqual("Assets/icon.png", catalog.FindAddress("main", "ui/icon", "sprite").Location);
            Assert.IsNull(catalog.FindAddress("main", "ui/icon", "texture"));
            Assert.AreEqual("Assets/icon.png", catalog.Find("other", "1", allowUnique: true).Location);
            Assert.Throws<ArgumentException>(() => new ContentCatalog(new[] { new ContentGroup { Name = "x" }, new ContentGroup { Name = "x" } }));
        }

        sealed class LockHost : IStageLockHost
        {
            public int Windows; public object Top;
            public readonly List<string> Shown = new List<string>();
            public readonly HashSet<object> Parented = new HashSet<object>();
            int modals;
            public object LockKey(object target) => target is Node n ? (object)("node:" + n.Name) : target;
            public object NodeKey(object node) => ((Node)node).Name;
            public string ContextKind(object context) => context is KeyValuePair<string, object> pair ? pair.Key : StageLockKinds.Always;
            public object ContextWindowId(object context) => ((KeyValuePair<string, object>)context).Value;
            public string DescribeContext(object context) => ContextKind(context);
            public object DefaultContext() => null;
            public bool SameValue(object a, object b) => Equals(a, b);
            public string KeyText(object key) => key?.ToString() ?? "null";
            public void WindowState(out int windowCount, out object topWindowId) { windowCount = Windows; topWindowId = Top; }
            public object CreateModal() => "modal" + (++modals);
            public bool HasParent(object modal) => Parented.Contains(modal);
            public void ShowStageModal(object modal) { Parented.Add(modal); Shown.Add("show " + modal); }
            public void RemoveFromParent(object modal) { Parented.Remove(modal); Shown.Add("hide " + modal); }
            public string ModalState(object modal) => HasParent(modal) ? "shown" : "hidden";
            public void AddOnTop(object node, object modal) { Parented.Add(modal); Shown.Add("top " + ((Node)node).Name + " " + modal); }
            public void Log(string message) => Shown.Add("log");
        }

        sealed class Node { public string Name; }

        [Test]
        public void Stage_locks_hold_by_key_and_follow_their_window_context()
        {
            var host = new LockHost();
            var locks = new StageLocks(host, "keep");
            locks.LockStage("load");
            locks.LockStage("load");
            locks.LockStage("keep");
            CollectionAssert.AreEqual(new object[] { "load", "keep" }, locks.LockIds());
            CollectionAssert.AreEqual(new[] { "show modal1" }, host.Shown, "the stage modal shows once, without debug logs");
            host.Windows = 1;
            locks.LockStage("idle", new KeyValuePair<string, object>(StageLockKinds.NoWindow, null));
            Assert.AreEqual(2, locks.LockIds().Count, "a lock whose context does not hold is not taken");
            host.Top = 7;
            locks.LockStage("top", new KeyValuePair<string, object>(StageLockKinds.TopWindow, 7));
            host.Top = 8;
            locks.RefreshLocks();
            CollectionAssert.AreEqual(new object[] { "load", "keep" }, locks.LockIds(), "a lock whose context stopped holding is dropped");
            locks.UnlockAll();
            CollectionAssert.AreEqual(new object[] { "keep" }, locks.LockIds(), "UnlockAll leaves the kept keys");
            locks.UnlockStage("keep");
            Assert.IsFalse(locks.IsLocked);
            Assert.AreEqual("hide modal1", host.Shown[host.Shown.Count - 1]);
            var panel = new Node { Name = "panel" };
            locks.LockNode(panel);
            locks.LockNode(panel);
            Assert.IsTrue(locks.IsLockNode(panel));
            locks.UnlockNode(panel);
            Assert.IsFalse(locks.IsLockNode(panel));
            locks.DebugLog = true;
            locks.LockStage("logged");
            Assert.AreEqual("log", host.Shown[host.Shown.Count - 1]);
        }

        [Test]
        public void Appended_subscribers_keep_their_order_and_later_ones_sort_among_them()
        {
            var bus = new EventBus();
            var calls = new List<string>();
            bus.Append("e", "z", null, _ => calls.Add("z"), () => "z");
            bus.Append("e", "a", null, _ => calls.Add("a"), () => "a");
            bus.Subscribe("e", "m", null, _ => calls.Add("m"), () => "m");
            bus.Emit("e");
            // The moved-in order stays (z before a); a new subscriber goes before the first greater name, as the source inserts.
            CollectionAssert.AreEqual(new[] { "m", "z", "a" }, calls);
            Assert.AreEqual(3, bus.SubscribersOf("e").Count);
            Assert.AreEqual(0, bus.SubscribersOf("none").Count);
        }

        [Test]
        public void Labels_read_by_the_project_become_the_current_table()
        {
            var labels = new Localization(new[] { "en" }, language => null);
            int reloads = 0;
            labels.Reloaded += () => reloads++;
            var entries = new[] { new KeyValuePair<string, string>("b", "B {0}"), new KeyValuePair<string, string>("2", "two"),
                                  new KeyValuePair<string, string>("b", "again {0}"), new KeyValuePair<string, string>("empty", "") };
            labels.Use(LabelTable.From(entries));
            Assert.AreEqual(1, reloads);
            Assert.AreEqual("again x", labels.Get("b", new[] { "x" }), "a repeated key keeps its last text");
            Assert.AreEqual("2", labels.KeyOf("two"));
            Assert.IsNull(labels.Get("empty"));
            Assert.Throws<ArgumentException>(() => LabelTable.From(new[] { new KeyValuePair<string, string>("k", null) }));
        }

        [Test]
        public void Labels_load_on_demand_format_placeholders_and_keep_the_previous_language_without_a_file()
        {
            var files = new Dictionary<string, string> {
                ["en"] = "{\"hello\":\"Hi {0}, {1}\",\"2\":\"two\",\"1\":\"one\",\"empty\":\"\",\"same\":\"one\"}",
                ["fr"] = "{\"hello\":\"Salut {0}\"}" };
            int reads = 0;
            var labels = new Localization(new[] { "en", "fr", "de" }, language => { reads++; return files.TryGetValue(language, out var json) ? json : null; });
            int reloaded = 0;
            labels.Reloaded += () => reloaded++;
            Assert.AreEqual("fr", labels.ResolveStartLanguage(null, 1, "en"));
            Assert.AreEqual("saved", labels.ResolveStartLanguage("saved", 1, "en"));
            Assert.AreEqual("en", labels.ResolveStartLanguage(null, -1, "en"));
            Assert.IsTrue(labels.SetLanguage("en"));
            Assert.IsFalse(labels.SetLanguage("en"));
            Assert.IsTrue(labels.Reload());
            // An argument holding "{1}" is replaced again by the next one, as the source texts expect; "$$" is a "$".
            Assert.AreEqual("Hi yx, y", labels.Get("hello", new[] { "{1}x", "y" }));
            Assert.AreEqual("Hi $&x, {1}", labels.Get("hello", new[] { "$$&x" }));
            Assert.IsNull(labels.Get("empty"));
            Assert.IsNull(labels.Get("missing"));
            // By text: array-index keys first, ascending, then the others in file order.
            Assert.AreEqual("1", labels.KeyOf("one"));
            Assert.IsTrue(labels.SetLanguage("de"));
            Assert.AreEqual(2, labels.LanguageIndex);
            Assert.IsFalse(labels.Reload());
            Assert.AreEqual("two", labels.TextOf("2"), "a language without a file keeps the previous labels");
            labels.SetLanguage("en");
            labels.Reload();
            Assert.AreEqual(2, reads, "a loaded table is not read again");
            Assert.AreEqual(2, reloaded);
            Assert.Throws<FormatException>(() => LabelTable.Parse("{\"a\":1}"));
        }
}
}
