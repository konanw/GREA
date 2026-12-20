using System;
using System.Collections.Generic;
using UnityEngine;

namespace Ferry.Services
{
    // The one place the game gets its pictures, sounds, texts and windows from, by key. ContentIndex is all of it at once: from the
    // scene in a project without updates, from downloaded bundles with them (Ferry.Updates).
    public interface IContent
    {
        Sprite Picture(string key);         // "Mists/wisp": folder and file name below Content/Images.
        AudioClip Sound(string key);        // File name below Content/Audio.
        string Text(string key);            // "Config/crew", "Labels/zh".
        GameObject Window(string name);     // Prefab name below Content/Prefabs/Windows.
    }

    // Filled by the menu Ferry > Refresh content index (Editor/ContentIndexer.cs), which runs by itself when files come or go.
    public sealed class ContentIndex : ScriptableObject, IContent
    {
        [Serializable] public struct Picture { public string key; public Sprite sprite; }
        public Picture[] pictures = Array.Empty<Picture>();
        public AudioClip[] sounds = Array.Empty<AudioClip>();
        public TextAsset[] config = Array.Empty<TextAsset>(), labels = Array.Empty<TextAsset>();
        public GameObject[] windows = Array.Empty<GameObject>();

        Dictionary<string, Sprite> pictureByKey;
        Dictionary<string, AudioClip> soundByKey;

        Sprite IContent.Picture(string key)
        {
            if (pictureByKey == null) { pictureByKey = new Dictionary<string, Sprite>(StringComparer.Ordinal); foreach (var one in pictures) pictureByKey[one.key] = one.sprite; }
            return pictureByKey.TryGetValue(key, out var found) ? found : throw new KeyNotFoundException("No picture " + key);
        }

        AudioClip IContent.Sound(string key)
        {
            if (soundByKey == null) { soundByKey = new Dictionary<string, AudioClip>(StringComparer.Ordinal); foreach (var one in sounds) soundByKey[one.name] = one; }
            return soundByKey.TryGetValue(key, out var found) ? found : throw new KeyNotFoundException("No sound " + key);
        }

        string IContent.Text(string key)
        {
            var parts = key.Split('/');
            foreach (var one in parts[0] == "Config" ? config : labels) if (one.name == parts[1]) return one.text;
            return null;
        }

        GameObject IContent.Window(string name) => Array.Find(windows, one => one.name == name) ?? throw new KeyNotFoundException("No window " + name);
    }
}
