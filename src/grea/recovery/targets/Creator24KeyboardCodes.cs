using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        static Record KeyboardCodes()
        {
            var codes = new Record();
            foreach (var (name, code) in new (string,int)[] {
            ("none", 0), ("back", 6), ("menu", 18), ("backspace", 8), ("tab", 9),
            ("enter", 13), ("shift", 16), ("ctrl", 17), ("alt", 18), ("pause", 19),
            ("capslock", 20), ("escape", 27), ("space", 32), ("pageup", 33), ("pagedown", 34),
            ("end", 35), ("home", 36), ("left", 37), ("up", 38), ("right", 39),
            ("down", 40), ("select", 41), ("insert", 45), ("Delete", 46), ("a", 65),
            ("b", 66), ("c", 67), ("d", 68), ("e", 69), ("f", 70),
            ("g", 71), ("h", 72), ("i", 73), ("j", 74), ("k", 75),
            ("l", 76), ("m", 77), ("n", 78), ("o", 79), ("p", 80),
            ("q", 81), ("r", 82), ("s", 83), ("t", 84), ("u", 85),
            ("v", 86), ("w", 87), ("x", 88), ("y", 89), ("z", 90),
            ("num0", 96), ("num1", 97), ("num2", 98), ("num3", 99), ("num4", 100),
            ("num5", 101), ("num6", 102), ("num7", 103), ("num8", 104), ("num9", 105),
            ("*", 106), ("+", 107), ("-", 109), ("numdel", 110), ("/", 111),
            ("f1", 112), ("f2", 113), ("f3", 114), ("f4", 115), ("f5", 116),
            ("f6", 117), ("f7", 118), ("f8", 119), ("f9", 120), ("f10", 121),
            ("f11", 122), ("f12", 123), ("numlock", 144), ("scrolllock", 145), (";", 186),
            ("semicolon", 186), ("equal", 187), ("=", 187), (",", 188), ("comma", 188),
            ("dash", 189), (".", 190), ("period", 190), ("forwardslash", 191), ("grave", 192),
            ("[", 219), ("openbracket", 219), ("backslash", 220), ("]", 221), ("closebracket", 221),
            ("quote", 222), ("dpadLeft", 1000), ("dpadRight", 1001), ("dpadUp", 1003), ("dpadDown", 1004),
            ("dpadCenter", 1005),
            }) {
                codes.Add(name, code);
            }
            return codes;
        }
    }
}
