using System;
using System.Linq;
using Grea.Game.Contracts;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace Grea.Game.Runtime
{
    // AudioVoices' sounds as AudioSources on one persistent object. While no scene brings an enabled AudioListener,
    // the object carries its own, so sounds stay audible; a scene's listener takes over when it arrives.
    public sealed class UnityAudioOutput : IAudioOutput, IDisposable
    {
        GameObject host;
        AudioListener fallback;

        public UnityAudioOutput()
        {
            SceneManager.sceneLoaded += Refresh;
        }

        public int Frame => Time.frameCount;

        public IAudioVoice Start(object clip, bool loop, float volume)
        {
            if (!(clip is AudioClip audio) || !audio) return null;
            if (!host)
            {
                host = new GameObject("Grea audio") { hideFlags = HideFlags.DontSave };
                UnityEngine.Object.DontDestroyOnLoad(host);
                Refresh(default, LoadSceneMode.Single);
            }
            var source = host.AddComponent<AudioSource>();
            source.playOnAwake = false;
            source.clip = audio;
            source.loop = loop;
            source.volume = volume;
            source.Play();
            return new Voice(source, audio);
        }

        void Refresh(Scene scene, LoadSceneMode mode)
        {
            if (!host) return;
            bool occupied = UnityEngine.Object.FindObjectsByType<AudioListener>(FindObjectsInactive.Exclude, FindObjectsSortMode.None)
                .Any(listener => listener != fallback && listener.enabled);
            if (!fallback && !occupied) fallback = host.AddComponent<AudioListener>();
            if (fallback) fallback.enabled = !occupied;
        }

        public void Dispose()
        {
            SceneManager.sceneLoaded -= Refresh;
            if (host) UnityEngine.Object.Destroy(host);
            host = null;
            fallback = null;
        }

        sealed class Voice : IAudioVoice
        {
            readonly AudioSource source;
            public Voice(AudioSource source, AudioClip clip) { this.source = source; Clip = clip; }
            public bool Alive => source;
            public object Clip { get; }
            public bool Loop { get => source.loop; set => source.loop = value; }
            public float Volume { get => source.volume; set => source.volume = value; }
            public bool IsPlaying => source.isPlaying;
            public double Time => source.time;
            public double Duration => source.clip ? source.clip.length : 0;
            public void Seek(double seconds)
            {
                var clip = source.clip;
                if (clip && !double.IsNaN(seconds))
                    source.timeSamples = (int)Math.Max(0, Math.Min(clip.samples - 1, seconds * clip.frequency));
            }
            public void Pause() => source.Pause();
            public void Resume() => source.UnPause();
            public void Release()
            {
                source.Stop();
                UnityEngine.Object.Destroy(source);
            }
        }
    }
}
