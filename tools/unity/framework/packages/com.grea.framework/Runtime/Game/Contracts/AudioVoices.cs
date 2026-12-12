using System;
using System.Collections.Generic;

namespace Grea.Game.Contracts
{
    // One sound the engine plays, as AudioVoices drives it; the engine adapter implements it (an AudioSource in Unity).
    public interface IAudioVoice
    {
        // False once the engine has released the sound behind it (a destroyed source).
        bool Alive { get; }
        object Clip { get; }
        bool Loop { get; set; }
        float Volume { get; set; }
        bool IsPlaying { get; }
        double Time { get; }
        double Duration { get; }
        // Moves the play position; the adapter keeps it inside the clip.
        void Seek(double seconds);
        void Pause();
        void Resume();
        // Stops the sound and releases it.
        void Release();
    }

    // Where voices come from: the engine's player, and the frame count a just-started voice is measured against.
    public interface IAudioOutput
    {
        IAudioVoice Start(object clip, bool loop, float volume);
        int Frame { get; }
    }

    public enum AudioVoiceState { Error = -1, Initializing = 0, Playing = 1, Paused = 2, Stopped = 3 }

    // Sounds by id with a music channel and an effects channel, as a game's audio engine keeps them: each Play
    // returns a new id (-1 when there is no clip); at most MaxInstances voices play one clip, the oldest stopping
    // first; music and effects each have a volume; pausing all remembers what it paused so resuming all brings back
    // exactly those. A voice that stops on its own is released by Advance, which reports its finish callback.
    // Iteration is in id order, the order the voices started.
    public sealed class AudioVoices
    {
        public const int None = -1;

        sealed class Voice
        {
            public IAudioVoice Sound;
            public int StartedFrame;
            public bool Paused;
            public object Finish;
        }

        readonly IAudioOutput output;
        readonly SortedDictionary<int, Voice> voices = new SortedDictionary<int, Voice>();
        readonly HashSet<int> paused = new HashSet<int>(), effectsPaused = new HashSet<int>();
        int nextId, maxInstances = 24;

        public AudioVoices(IAudioOutput output) { this.output = output ?? throw new ArgumentNullException(nameof(output)); }

        public int Music { get; private set; } = None;
        public float MusicVolume { get; private set; } = 1;
        public float EffectsVolume { get; private set; } = 1;
        public int Count => voices.Count;

        public int MaxInstances
        {
            get => maxInstances;
            set => maxInstances = Math.Max(1, value);
        }

        public int Play(object clip, bool loop, float volume)
        {
            if (clip == null) return None;
            var same = new List<int>();
            foreach (var pair in voices) if (Equals(pair.Value.Sound.Clip, clip)) same.Add(pair.Key);
            for (int i = 0; i <= same.Count - maxInstances; i++) Stop(same[i], false, null);
            var sound = output.Start(clip, loop, Clamp(volume));
            if (sound == null) return None;
            int id = ++nextId;
            voices.Add(id, new Voice { Sound = sound, StartedFrame = output.Frame });
            return id;
        }

        public int PlayMusic(object clip, bool loop)
        {
            Stop(Music);
            return Music = Play(clip, loop, MusicVolume);
        }

        public int PlayEffect(object clip, bool loop) => Play(clip, loop, EffectsVolume);

        public AudioVoiceState State(int id)
        {
            var voice = Find(id);
            if (voice == null) return AudioVoiceState.Error;
            if (voice.Paused) return AudioVoiceState.Paused;
            if (voice.Sound.IsPlaying) return AudioVoiceState.Playing;
            return output.Frame - voice.StartedFrame <= 1 ? AudioVoiceState.Initializing : AudioVoiceState.Stopped;
        }

        // The voice's sound while it is alive, else null: what the engine's per-voice getters and setters act on.
        public IAudioVoice Sound(int id) => Find(id)?.Sound;

        public bool SetFinish(int id, object finish)
        {
            var voice = Find(id);
            if (voice == null) return false;
            voice.Finish = finish;
            return true;
        }

        public bool Pause(int id)
        {
            var voice = Find(id);
            if (voice == null) return false;
            if (!voice.Paused) { voice.Sound.Pause(); voice.Paused = true; }
            return true;
        }

        public void Resume(int id)
        {
            var voice = Find(id);
            if (voice == null || !voice.Paused) return;
            voice.Sound.Resume();
            voice.Paused = false;
            voice.StartedFrame = output.Frame;
        }

        // Pauses what is playing and remembers it, adding to what an earlier PauseAll remembered.
        public void PauseAll() => PauseMany(paused, false);
        public void ResumeAll() => ResumeMany(paused);
        // Effects only: what this call pauses replaces what an earlier PauseAllEffects remembered.
        public void PauseAllEffects() => PauseMany(effectsPaused, true);
        public void ResumeAllEffects() => ResumeMany(effectsPaused);

        public bool Stop(int id) => Stop(id, false, null);
        public void StopAll() => StopWhere((id, voice) => true);
        // Effects that are not paused; paused effects keep waiting for a resume.
        public void StopAllEffects() => StopWhere((id, voice) => id != Music && !voice.Paused);
        public void StopClip(object clip) => StopWhere((id, voice) => Equals(voice.Sound.Clip, clip));
        public void StopMusic() => Stop(Music);
        public void PauseMusic() => Pause(Music);
        public void ResumeMusic() => Resume(Music);

        public void SetMusicVolume(float volume)
        {
            MusicVolume = Clamp(volume);
            var voice = Find(Music);
            if (voice != null) voice.Sound.Volume = MusicVolume;
        }

        public void SetEffectsVolume(float volume)
        {
            EffectsVolume = Clamp(volume);
            foreach (var pair in voices)
                if (pair.Key != Music && pair.Value.Sound.Alive) pair.Value.Sound.Volume = EffectsVolume;
        }

        // Each frame: voices that have stopped on their own are released, then finished(id, finish callback) runs for
        // each in id order. A failing callback goes to failed; the others still run.
        public void Advance(Action<int, object> finished, Action<Exception> failed = null)
        {
            var done = new List<int>();
            foreach (var pair in voices) if (State(pair.Key) == AudioVoiceState.Stopped) done.Add(pair.Key);
            foreach (int id in done) Stop(id, true, (finish, error) => { if (failed == null) throw error; failed(error); }, finished);
        }

        Voice Find(int id) => voices.TryGetValue(id, out var voice) && voice.Sound.Alive ? voice : null;

        void PauseMany(HashSet<int> ids, bool effectsOnly)
        {
            if (effectsOnly) ids.Clear();
            var playing = new List<int>();
            foreach (var pair in voices)
                if ((!effectsOnly || pair.Key != Music) && State(pair.Key) == AudioVoiceState.Playing) playing.Add(pair.Key);
            foreach (int id in playing) if (Pause(id)) ids.Add(id);
        }

        void ResumeMany(HashSet<int> ids)
        {
            foreach (int id in new List<int>(ids)) Resume(id);
            ids.Clear();
        }

        bool Stop(int id, bool completed, Action<object, Exception> failed, Action<int, object> finished = null)
        {
            if (!voices.TryGetValue(id, out var voice)) return false;
            voices.Remove(id); paused.Remove(id); effectsPaused.Remove(id);
            if (voice.Sound.Alive) voice.Sound.Release();
            if (completed && finished != null && voice.Finish != null)
            {
                try { finished(id, voice.Finish); }
                catch (Exception error) { if (failed == null) throw; failed(voice.Finish, error); }
            }
            return true;
        }

        void StopWhere(Func<int, Voice, bool> select)
        {
            var chosen = new List<int>();
            foreach (var pair in voices) if (select(pair.Key, pair.Value)) chosen.Add(pair.Key);
            foreach (int id in chosen) Stop(id, false, null);
        }

        static float Clamp(float volume) => float.IsNaN(volume) ? 1f : Math.Max(0f, Math.Min(1f, volume));
    }
}
