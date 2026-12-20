using System;
using System.Collections.Generic;
using Grea.Game.Contracts;
using Grea.Game.Runtime;
using UnityEngine;

namespace Ferry.Services
{
    // Music and effects by name, on the framework's AudioVoices.
    public sealed class Sounds : IDisposable
    {
        const float SameSoundPause = .05f;
        readonly IContent content;
        readonly UnityAudioOutput output = new UnityAudioOutput();
        readonly AudioVoices voices;
        readonly Dictionary<string, float> last = new Dictionary<string, float>(StringComparer.Ordinal);
        string music;

        public Sounds(IContent content) { this.content = content; voices = new AudioVoices(output) { MaxInstances = 6 }; }

        public void SetVolumes(float musicVolume, float effectsVolume) { voices.SetMusicVolume(musicVolume); voices.SetEffectsVolume(effectsVolume); }

        // A battle asks for the same sound many times a second; only the first of them is heard.
        public void Play(string name)
        {
            float now = Time.unscaledTime;
            if (last.TryGetValue(name, out float before) && now - before < SameSoundPause) return;
            last[name] = now;
            voices.PlayEffect(content.Sound(name), false);
        }

        public void Music(string name)
        {
            if (music == name) return;
            music = name;
            voices.StopMusic();
            voices.PlayMusic(content.Sound(name), true);
        }

        public void Pause(bool paused) { if (paused) voices.PauseAll(); else voices.ResumeAll(); }
        public void Advance() => voices.Advance((id, finish) => { });
        public void Dispose() { voices.StopAll(); output.Dispose(); }
    }
}
