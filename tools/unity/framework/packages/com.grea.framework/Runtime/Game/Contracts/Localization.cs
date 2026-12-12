using System;
using System.Collections.Generic;

namespace Grea.Game.Contracts
{
    // The current language and its label table. The project gives the languages it ships and how to read one
    // language's label file (a flat JSON object of key to text); tables load on demand and stay loaded.
    public sealed class Localization
    {
        readonly Dictionary<string, LabelTable> loaded = new Dictionary<string, LabelTable>(StringComparer.Ordinal);
        readonly Func<string, string> readTable;
        LabelTable table = LabelTable.Empty;

        public Localization(IReadOnlyList<string> languages, Func<string, string> readTable)
        {
            Languages = languages ?? throw new ArgumentNullException(nameof(languages));
            this.readTable = readTable ?? throw new ArgumentNullException(nameof(readTable));
        }

        public IReadOnlyList<string> Languages { get; }

        // Empty until a language is chosen; the index is -1 for a language outside Languages.
        public string Language { get; private set; } = string.Empty;
        public int LanguageIndex { get; private set; } = -1;
        public bool HasLanguage => !string.IsNullOrEmpty(Language);

        // Raised after a language's labels have been loaded, in subscription order.
        public event Action Reloaded;

        // The saved choice wins; else a valid preferred index; else what the project derives from the system.
        public string ResolveStartLanguage(string saved, int preferredIndex, string systemDefault)
        {
            if (!string.IsNullOrEmpty(saved)) return saved;
            if (preferredIndex >= 0) return preferredIndex < Languages.Count ? Languages[preferredIndex] : null;
            return systemDefault;
        }

        // False when the language is already current; the labels change on Reload.
        public bool SetLanguage(string language)
        {
            language = language ?? string.Empty;
            if (language == Language) return false;
            Language = language;
            LanguageIndex = -1;
            for (int i = 0; i < Languages.Count; i++) if (Languages[i] == language) { LanguageIndex = i; break; }
            return true;
        }

        // Loads the current language's labels; a language without a label file keeps the previous ones.
        public bool Reload()
        {
            if (!loaded.TryGetValue(Language, out var next))
            {
                string json = readTable(Language);
                if (json == null) return false;
                loaded[Language] = next = LabelTable.Parse(json);
            }
            table = next;
            Reloaded?.Invoke();
            return true;
        }

        // A table the project loaded itself (labels a source program read and assigned) becomes the current
        // language's labels, as Reload would make them.
        public void Use(LabelTable labels)
        {
            table = labels ?? throw new ArgumentNullException(nameof(labels));
            Reloaded?.Invoke();
        }

        // Missing and empty labels both return null; arguments fill {0}, {1}, ... as LabelTemplate does.
        public string Get(string key, IReadOnlyList<string> arguments = null)
        {
            if (key == null || !table.TryGet(key, out var text) || text.Length == 0) return null;
            return LabelTemplate.Format(text, arguments);
        }

        public string TextOf(string key) => key != null && table.TryGet(key, out var text) ? text : null;

        public string KeyOf(string text) => text == null ? null : table.KeyOf(text);
    }
}
