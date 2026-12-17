// JavaScript value semantics the rule-lowered game code still needs. Plain C#: no Unity, no source runtime.
using System;
using System.Collections.Generic;
using System.Globalization;

namespace Grea.Native
{
    /// <summary>JavaScript value semantics that a typed column or local still needs.</summary>
    public static class GreaValues
    {
        /// <summary>Number(text): empty or blank is 0, anything unparsable is NaN.</summary>
        public static double ToNumber(string text)
        {
            if (text == null) return 0;
            var trimmed = text.Trim();
            if (trimmed.Length == 0) return 0;
            return double.TryParse(trimmed, NumberStyles.Float, CultureInfo.InvariantCulture, out var value) ? value : double.NaN;
        }

        /// <summary>parseInt(text) for the decimal prefix; no digits gives 0 where JavaScript gives NaN.</summary>
        public static int ParseInt(string text)
        {
            if (string.IsNullOrEmpty(text)) return 0;
            var s = text.TrimStart();
            var end = s.Length > 0 && (s[0] == '-' || s[0] == '+') ? 1 : 0;
            while (end < s.Length && char.IsDigit(s[end])) end++;
            return int.TryParse(s.Substring(0, end), NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var value) ? value : 0;
        }

        /// <summary>String.prototype.replace with a string pattern replaces the first match only.</summary>
        public static string ReplaceFirst(string text, string pattern, string value)
        {
            var at = text.IndexOf(pattern, StringComparison.Ordinal);
            return at < 0 ? text : text.Substring(0, at) + value + text.Substring(at + pattern.Length);
        }

        /// <summary>JavaScript `a || b` on numbers: b when a is absent, 0 or NaN.</summary>
        public static int Or(int? a, int b) => a.HasValue && a.Value != 0 ? a.Value : b;
        public static long Or(long? a, long b) => a.HasValue && a.Value != 0 ? a.Value : b;
        public static double Or(double? a, double b) => a.HasValue && a.Value != 0 && !double.IsNaN(a.Value) ? a.Value : b;
        public static int? Or(int? a, int? b) => a.HasValue && a.Value != 0 ? a : b;
        /// <summary>JavaScript `a || b` on strings: b when a is null or empty.</summary>
        public static string Or(string a, string b) => string.IsNullOrEmpty(a) ? b : a;

        /// <summary>Math.round: halves round toward positive infinity.</summary>
        public static double RoundHalfUp(double value) => Math.Floor(value + 0.5);
    }

    /// <summary>Typed configuration sheets; the project binds where the exported JSON tables come from.</summary>
    public static class GameConfig
    {
        public interface ISource
        {
            Dictionary<TKey, TRow> Load<TKey, TRow>(string table, string sheet);
        }

        public static ISource Source;
        static readonly Dictionary<string, object> Loaded = new Dictionary<string, object>();

        public static Dictionary<TKey, TRow> Sheet<TKey, TRow>(string table, string sheet)
        {
            var key = table + "/" + sheet;
            if (Loaded.TryGetValue(key, out var found)) return (Dictionary<TKey, TRow>)found;
            if (Source == null) throw new InvalidOperationException("GameConfig.Source is not bound");
            var rows = Source.Load<TKey, TRow>(table, sheet);
            Loaded[key] = rows;
            return rows;
        }
    }
}
