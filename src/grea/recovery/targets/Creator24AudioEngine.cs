using System;
using Grea.Game.Contracts;
using Grea.Game.Runtime;
using UnityEngine;
using Record = @@NAMESPACE@@.@@ADAPTER@@Object;
using V = @@NAMESPACE@@.@@ADAPTER@@;

namespace Grea
{
    // cc.audioEngine on the standard framework (com.grea.framework): AudioVoices keeps the ids, the music and effects
    // channels, the instance limit and the pause bookkeeping; UnityAudioOutput plays the clips. This file only turns
    // the engine's JavaScript calls into those operations, with the engine's argument conversions.
    public static class Creator24AudioEngine
    {
        static AudioVoices voices;
        static UnityAudioOutput output;

        public static void Open()
        {
            Close();
            output = new UnityAudioOutput();
            voices = new AudioVoices(output);
            var api = new Record {
                {"AudioState", new Record {
                    {"ERROR", (int)AudioVoiceState.Error}, {"INITIALZING", (int)AudioVoiceState.Initializing},
                    {"PLAYING", (int)AudioVoiceState.Playing}, {"PAUSED", (int)AudioVoiceState.Paused}, {"STOPPED", (int)AudioVoiceState.Stopped}
                }}
            };
            void Read(string name, int arity, Func<object[],object> method) =>
                api.DefineHidden(name, V.HostFunction(arity, (r,a) => method(a)));
            void Write(string name, int arity, Action<object[]> method) =>
                Read(name, arity, a => { method(a); return V.Undefined; });
            Read("play", 3, a => voices.Play(Clip(Arg(a)), V.Truth(Arg(a,1)), Volume(Arg(a,2))));
            Write("setLoop", 2, a => Use(Id(a), sound => sound.Loop = V.Truth(Arg(a,1))));
            Read("isLoop", 1, a => voices.Sound(Id(a))?.Loop ?? false);
            Write("setVolume", 2, a => Use(Id(a), sound => sound.Volume = Volume(Arg(a,1))));
            Read("getVolume", 1, a => (double)(voices.Sound(Id(a))?.Volume ?? 1f));
            Read("setCurrentTime", 2, a => Use(Id(a), sound => sound.Seek(V.ToNumber(Arg(a,1)))));
            Read("getCurrentTime", 1, a => voices.Sound(Id(a))?.Time ?? 0.0);
            Read("getDuration", 1, a => voices.Sound(Id(a))?.Duration ?? 0.0);
            Read("getState", 1, a => (int)voices.State(Id(a)));
            Read("isPlaying", 1, a => voices.State(Id(a)) == AudioVoiceState.Playing);
            Write("setFinishCallback", 2, a => voices.SetFinish(Id(a), Arg(a,1)));
            Read("pause", 1, a => voices.Pause(Id(a)));
            Write("pauseAll", 0, a => voices.PauseAll());
            Write("resume", 1, a => voices.Resume(Id(a)));
            Write("resumeAll", 0, a => voices.ResumeAll());
            Read("stop", 1, a => voices.Stop(Id(a)));
            Write("stopAll", 0, a => voices.StopAll());
            Write("setMaxAudioInstance", 1, a => voices.MaxInstances = (int)V.ToInteger(Arg(a)));
            Read("getMaxAudioInstance", 0, a => voices.MaxInstances);
            Write("uncache", 1, a => { var clip = Clip(Arg(a)); if (clip) voices.StopClip(clip); });
            Write("uncacheAll", 0, a => voices.StopAll());
            Read("playMusic", 2, a => voices.PlayMusic(Clip(Arg(a)), V.Truth(Arg(a,1))));
            Write("stopMusic", 0, a => voices.StopMusic());
            Write("pauseMusic", 0, a => voices.PauseMusic());
            Write("resumeMusic", 0, a => voices.ResumeMusic());
            Read("getMusicVolume", 0, a => (double)voices.MusicVolume);
            Read("setMusicVolume", 1, a => { voices.SetMusicVolume(Volume(Arg(a))); return (double)voices.MusicVolume; });
            Read("isMusicPlaying", 0, a => voices.State(voices.Music) == AudioVoiceState.Playing);
            Read("playEffect", 2, a => voices.PlayEffect(Clip(Arg(a)), V.Truth(Arg(a,1))));
            Write("setEffectsVolume", 1, a => voices.SetEffectsVolume(Volume(Arg(a))));
            Read("getEffectsVolume", 0, a => (double)voices.EffectsVolume);
            Read("pauseEffect", 1, a => voices.Pause(Id(a)));
            Write("pauseAllEffects", 0, a => voices.PauseAllEffects());
            Write("resumeEffect", 1, a => voices.Resume(Id(a)));
            Write("resumeAllEffects", 0, a => voices.ResumeAllEffects());
            Read("stopEffect", 1, a => voices.Stop(Id(a)));
            Write("stopAllEffects", 0, a => voices.StopAllEffects());
            V.BindHostPath("cc.audioEngine", api);
            Application.quitting -= Close;
            Application.quitting += Close;
        }

        static object Arg(object[] args, int index = 0) => index < args.Length ? args[index] : (object)V.Undefined;
        static int Id(object[] args) => V.IsNullish(Arg(args)) ? AudioVoices.None : (int)V.ToInteger(Arg(args));
        static AudioClip Clip(object view) => CreatorAssetPackages.Native(view) as AudioClip;
        static float Volume(object value)
        {
            double volume = V.ToNumber(value);
            return double.IsNaN(volume) ? 1f : Mathf.Clamp01((float)volume);
        }

        static bool Use(int id, Action<IAudioVoice> method)
        {
            var sound = voices.Sound(id);
            if (sound == null) return false;
            method(sound);
            return true;
        }

        // Each frame: a voice that stopped on its own calls its finish callback, as the engine's audio does.
        public static void Advance() => voices?.Advance((id, finish) => {
            if (!V.IsCallable(finish)) return;
            try { V.CallFunction(finish, V.Undefined); }
            catch (Exception error) { V.LogSink("error", V.DescribeThrown((object)V.Caught(error))); }
        });

        static void Close()
        {
            voices?.StopAll();
            output?.Dispose();
            voices = null;
            output = null;
        }
    }
}
