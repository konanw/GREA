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
        const float SameSoundPause = .05f, FadeOut = .45f, FadeIn = .3f, Lowered = .5f;
        // What is heard many times in a row has several takes: name, name-2, name-3. One of them is played, never the same twice in a row.
        static readonly Dictionary<string, int> Takes = new Dictionary<string, int>(StringComparer.Ordinal) { ["tap"] = 2, ["lamp"] = 3, ["hit"] = 3, ["critical"] = 2, ["parry"] = 2, ["fall"] = 3 };
        // The music steps back for these.
        static readonly HashSet<string> Loud = new HashSet<string>(StringComparer.Ordinal) { "boss", "boss-fall", "wave", "sink", "victory", "defeat" };
        readonly IContent content;
        readonly UnityAudioOutput output = new UnityAudioOutput();
        readonly AudioVoices voices;
        readonly Dictionary<string, float> last = new Dictionary<string, float>(StringComparer.Ordinal);
        string music, next; float musicVolume = 1, fade = 1, step = 1; int take;

        public Sounds(IContent content) { this.content = content; voices = new AudioVoices(output) { MaxInstances = 6 }; }

        public void SetVolumes(float musicVolume, float effectsVolume) { this.musicVolume = musicVolume; voices.SetMusicVolume(musicVolume * fade * step); voices.SetEffectsVolume(effectsVolume); }

        // A battle asks for the same sound many times a second; only the first of them is heard.
        public void Play(string name)
        {
            float now = Time.unscaledTime;
            if (last.TryGetValue(name, out float before) && now - before < SameSoundPause) return;
            last[name] = now;
            if (Loud.Contains(name) || name.StartsWith("skill-", StringComparison.Ordinal)) step = Lowered;
            if (Takes.TryGetValue(name, out int takes)) { take = (take + UnityEngine.Random.Range(1, takes)) % takes; if (take > 0) name += "-" + (take + 1); }
            voices.PlayEffect(content.Sound(name), false);
        }

        public void Music(string name)
        {
            next = name;
            if (music == null) Begin();
        }

        public void Pause(bool paused) { if (paused) voices.PauseAll(); else voices.ResumeAll(); }

        void Begin() { music = next; fade = 0; voices.PlayMusic(content.Sound(music), true); voices.SetMusicVolume(0); }

        // Each frame: one music goes before the next one comes, and what stepped back comes forward again.
        public void Advance()
        {
            float seconds = Mathf.Min(.1f, Time.unscaledDeltaTime);
            fade = Mathf.MoveTowards(fade, next == music ? 1 : 0, seconds / (next == music ? FadeIn : FadeOut)); step = Mathf.MoveTowards(step, 1, seconds * .45f);
            if (next != music && fade <= 0) Begin();
            voices.SetMusicVolume(musicVolume * fade * step);
            voices.Advance((id, finish) => { });
        }
        public void Dispose() { voices.StopAll(); output.Dispose(); }
    }
}
