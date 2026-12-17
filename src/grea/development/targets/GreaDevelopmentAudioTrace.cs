#if GREA_HAS_AUDIO
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEngine;

namespace GreaDevelopment.Tools {
    /// <summary>
    /// Audio evidence for QA Players, enabled by GREA_AUDIO_TRACE=&lt;directory&gt;; each process writes `run-N/`. `clips.jsonl` gets one line per
    /// AudioSource start (realtime seconds, clip name, loop, volume, pitch, mixer group), sampled every 50 ms, and
    /// `mix.wav` records the AudioListener output (16-bit PCM at the output rate) while the game keeps playing it.
    /// The trace is evidence of which clips the game started and what it rendered, not of what a speaker produced.
    /// GREA_AUDIO_TRACE_FRAMES=&lt;seconds&gt; also saves the viewport (or screen) every interval as
    /// `frames/&lt;realtime&gt;.jpg`, on the same clock as the clip lines, so each screen can be matched to its sounds.
    /// </summary>
    public sealed class GreaDevelopmentAudioTrace : MonoBehaviour {
        public const string Variable = "GREA_AUDIO_TRACE";
        public const string FramesVariable = "GREA_AUDIO_TRACE_FRAMES";
        const float SampleSeconds = 0.05f;
        static GreaDevelopmentAudioTrace instance;
        readonly Dictionary<AudioSource, string> playing = new Dictionary<AudioSource, string>();
        readonly Dictionary<AudioSource, float> positions = new Dictionary<AudioSource, float>();
        StreamWriter clips;
        float next;
        AudioListener listener;
        GreaAudioTraceTapWriter writer;
        string directory;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void Boot() {
            var target = Environment.GetEnvironmentVariable(Variable);
            if (string.IsNullOrEmpty(target) || instance != null) return;
            var host = new GameObject("GreaDevelopmentAudioTrace") { hideFlags = HideFlags.HideAndDontSave };
            DontDestroyOnLoad(host);
            instance = host.AddComponent<GreaDevelopmentAudioTrace>();
        }

        void Awake() {
            // Awake runs inside AddComponent, so read the target here rather than after Boot returns.
            // Each Player process (a scene and its cold start) gets its own run-N folder under the target.
            var root = Environment.GetEnvironmentVariable(Variable);
            Directory.CreateDirectory(root);
            for (var n = 1; ; n++) {
                directory = Path.Combine(root, "run-" + n);
                if (!Directory.Exists(directory)) break;
            }
            Directory.CreateDirectory(directory);
            clips = new StreamWriter(Path.Combine(directory, "clips.jsonl"), false, new UTF8Encoding(false)) {
                AutoFlush = true, NewLine = "\n"
            };
            var config = AudioSettings.GetConfiguration();
            Write("{\"event\":\"start\",\"t\":" + Number(Time.realtimeSinceStartup) +
                  ",\"sampleRate\":" + config.sampleRate + ",\"speakerMode\":\"" + config.speakerMode + "\"}");
            if (float.TryParse(Environment.GetEnvironmentVariable(FramesVariable), NumberStyles.Float,
                    CultureInfo.InvariantCulture, out var interval) && interval >= 0.2f)
                StartCoroutine(Frames(interval));
        }

        System.Collections.IEnumerator Frames(float interval) {
#if !GREA_HAS_IMAGECONVERSION
            Write("{\"event\":\"frames-unavailable\",\"reason\":\"enable com.unity.modules.imageconversion\"}");
            yield break;
#else
            var folder = Path.Combine(directory, "frames");
            Directory.CreateDirectory(folder);
            var wait = new WaitForSecondsRealtime(interval);
            var end = new WaitForEndOfFrame();
            while (true) {
                yield return wait;
                yield return end;
                var t = Time.realtimeSinceStartup;
                GreaDevelopmentViewport.Draw();
                var frame = GreaDevelopmentViewport.Capture();
#if GREA_HAS_SCREENCAPTURE
                if (frame == null) frame = ScreenCapture.CaptureScreenshotAsTexture();
#else
                if (frame == null && !GreaViewportScreen.Active) {
                    Write("{\"event\":\"frames-unavailable\",\"reason\":\"set GREA_VIEWPORT or enable com.unity.modules.screencapture\"}");
                    yield break;
                }
#endif
                if (frame == null) continue;
                var name = t.ToString("0000.0", CultureInfo.InvariantCulture) + ".jpg";
                File.WriteAllBytes(Path.Combine(folder, name), frame.EncodeToJPG(80));
                Destroy(frame);
                Write("{\"event\":\"frame\",\"t\":" + Number(t) + ",\"file\":\"frames/" + name + "\"}");
            }
#endif
        }

        void Update() {
            AttachTap();
            if (Time.realtimeSinceStartup < next) return;
            next = Time.realtimeSinceStartup + SampleSeconds;
            var seen = new HashSet<AudioSource>();
            foreach (var source in FindObjectsByType<AudioSource>(FindObjectsInactive.Exclude, FindObjectsSortMode.None)) {
                if (source == null || !source.isPlaying || source.clip == null) continue;
                var id = source;
                seen.Add(id);
                var name = source.clip.name;
                var time = source.time;
                // A new clip, or the same clip restarted from (near) its beginning, is a new start.
                var restarted = positions.TryGetValue(id, out var last) && time + 0.02f < last && !source.loop;
                if (!playing.TryGetValue(id, out var current) || current != name || restarted) {
                    playing[id] = name;
                    var group = source.outputAudioMixerGroup != null ? source.outputAudioMixerGroup.name : "";
                    Write("{\"event\":\"play\",\"t\":" + Number(Time.realtimeSinceStartup) + ",\"clip\":\"" + Escape(name) +
                          "\",\"length\":" + Number(source.clip.length) + ",\"loop\":" + (source.loop ? "true" : "false") +
                          ",\"volume\":" + Number(source.volume) + ",\"pitch\":" + Number(source.pitch) +
                          ",\"group\":\"" + Escape(group) + "\",\"object\":\"" + Escape(source.gameObject.name) + "\"}");
                }
                positions[id] = time;
            }
            if (seen.Count != playing.Count) {
                var stopped = new List<AudioSource>();
                foreach (var id in playing.Keys) if (!seen.Contains(id)) stopped.Add(id);
                foreach (var id in stopped) { playing.Remove(id); positions.Remove(id); }
            }
        }

        void AttachTap() {
            if (listener != null && listener.isActiveAndEnabled) return;
            listener = FindFirstObjectByType<AudioListener>();
            if (listener == null) return;
            // One file for the whole run: the tap follows the active listener across scenes.
            if (writer == null) writer = new GreaAudioTraceTapWriter(Path.Combine(directory, "mix.wav"));
            if (listener.GetComponent<GreaAudioTraceTap>() == null) writer.Attach(listener.gameObject);
            Write("{\"event\":\"listener\",\"t\":" + Number(Time.realtimeSinceStartup) + ",\"object\":\"" +
                  Escape(listener.gameObject.name) + "\"}");
        }

        void Write(string line) {
            lock (this) clips?.WriteLine(line);
        }

        void OnApplicationQuit() => Close();
        void OnDestroy() => Close();

        void Close() {
            writer?.Finish();
            lock (this) { clips?.Dispose(); clips = null; }
        }

        static string Number(float value) => value.ToString("0.###", CultureInfo.InvariantCulture);
        static string Escape(string value) => value.Replace("\\", "\\\\").Replace("\"", "\\\"");
    }

    /// <summary>Receives the listener's mixed output on the audio thread.</summary>
    public sealed class GreaAudioTraceTap : MonoBehaviour {
        internal GreaAudioTraceTapWriter Writer;
        void OnAudioFilterRead(float[] data, int channels) => Writer?.Append(data, channels);
    }

    /// <summary>Streams 16-bit PCM to a WAV file and patches its header sizes when finished.</summary>
    public sealed class GreaAudioTraceTapWriter {
        readonly FileStream stream;
        readonly object gate = new object();
        int channels;
        long bytes;
        byte[] buffer = new byte[0];

        public GreaAudioTraceTapWriter(string path) {
            stream = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.Read);
            stream.Write(new byte[44], 0, 44);
        }

        public void Attach(GameObject host) {
            var tap = host.AddComponent<GreaAudioTraceTap>();
            tap.hideFlags = HideFlags.HideAndDontSave;
            tap.Writer = this;
        }

        public void Append(float[] data, int count) {
            lock (gate) {
                if (channels == 0) channels = count;
                if (count != channels || !stream.CanWrite) return;
                if (buffer.Length < data.Length * 2) buffer = new byte[data.Length * 2];
                for (var i = 0; i < data.Length; i++) {
                    var sample = (short)Mathf.Clamp(Mathf.RoundToInt(data[i] * 32767f), -32768, 32767);
                    buffer[i * 2] = (byte)sample;
                    buffer[i * 2 + 1] = (byte)(sample >> 8);
                }
                stream.Write(buffer, 0, data.Length * 2);
                bytes += data.Length * 2;
            }
        }

        public void Finish() {
            lock (gate) {
                if (!stream.CanWrite) return;
                var rate = AudioSettings.outputSampleRate;
                var channelCount = channels == 0 ? 2 : channels;
                stream.Seek(0, SeekOrigin.Begin);
                var header = new BinaryWriter(stream, Encoding.ASCII, true);
                header.Write(Encoding.ASCII.GetBytes("RIFF")); header.Write((int)(36 + bytes));
                header.Write(Encoding.ASCII.GetBytes("WAVEfmt ")); header.Write(16); header.Write((short)1);
                header.Write((short)channelCount); header.Write(rate); header.Write(rate * channelCount * 2);
                header.Write((short)(channelCount * 2)); header.Write((short)16);
                header.Write(Encoding.ASCII.GetBytes("data")); header.Write((int)bytes);
                header.Flush();
                stream.Dispose();
            }
        }
    }
}
#endif
