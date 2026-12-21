// Saves again and again until somebody kills the process, and says afterwards what is left. Compiled together with the framework's FileSaveStore.
using System;
using System.IO;
using Grea.Foundation.Runtime;

static class Program
{
    static readonly string Filler = new string('.', 3000);     // About the size of a save of the sample game.
    static string Text(int number) => number + Filler + number;
    static string Judge(string text)
    {
        if (string.IsNullOrEmpty(text)) return "damaged";
        int end = text.IndexOf('.');
        return end > 0 && int.TryParse(text.Substring(0, end), out int number) && text == Text(number) ? "whole" : "damaged";
    }
    static string Try(Func<string> work) { try { return work(); } catch (Exception error) { return error.GetType().Name; } }

    static void Main(string[] arguments)
    {
        string way = arguments[0], root = arguments[1], place = Path.Combine(root, "player", "save.v1");
        var store = new FileSaveStore(root, "player", "test", false);
        Directory.CreateDirectory(Path.GetDirectoryName(place));
        switch (way)
        {
            case "overwrite": File.WriteAllText(place, Text(0)); Console.WriteLine("ready"); for (int number = 1; ; number++) File.WriteAllText(place, Text(number));
            case "beside": store.Write(Text(0)); Console.WriteLine("ready"); for (int number = 1; ; number++) store.Write(Text(number));
            case "read": Console.WriteLine(Judge(File.ReadAllText(place))); break;
            case "start":   // What a game finds: the save, whether it can save again, and the same after Recover.
                Console.WriteLine(string.Join(" ", File.Exists(place) ? Try(() => Judge(store.Read())) : "missing", Try(() => { store.Write(Text(1)); return "saves"; }),
                                              Try(store.Recover), Try(() => Judge(store.Read())), Try(() => { store.Write(Text(2)); return "saves"; })));
                break;
        }
    }
}
