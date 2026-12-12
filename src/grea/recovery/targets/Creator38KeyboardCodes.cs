using Record = @@NAMESPACE@@.@@ADAPTER@@Object;

namespace Grea
{
    public static partial class SourceEngineNodes
    {
        static Record KeyboardCodes()
        {
            var codes = new Record();
            foreach (var (name, code) in new (string,int)[] {
            ("NONE", 0), ("MOBILE_BACK", 6), ("BACKSPACE", 8), ("TAB", 9), ("ENTER", 13),
            ("SHIFT_LEFT", 16), ("CTRL_LEFT", 17), ("ALT_LEFT", 18), ("PAUSE", 19), ("CAPS_LOCK", 20),
            ("ESCAPE", 27), ("SPACE", 32), ("PAGE_UP", 33), ("PAGE_DOWN", 34), ("END", 35),
            ("HOME", 36), ("ARROW_LEFT", 37), ("ARROW_UP", 38), ("ARROW_RIGHT", 39), ("ARROW_DOWN", 40),
            ("INSERT", 45), ("DELETE", 46), ("DIGIT_0", 48), ("DIGIT_1", 49), ("DIGIT_2", 50),
            ("DIGIT_3", 51), ("DIGIT_4", 52), ("DIGIT_5", 53), ("DIGIT_6", 54), ("DIGIT_7", 55),
            ("DIGIT_8", 56), ("DIGIT_9", 57), ("KEY_A", 65), ("KEY_B", 66), ("KEY_C", 67),
            ("KEY_D", 68), ("KEY_E", 69), ("KEY_F", 70), ("KEY_G", 71), ("KEY_H", 72),
            ("KEY_I", 73), ("KEY_J", 74), ("KEY_K", 75), ("KEY_L", 76), ("KEY_M", 77),
            ("KEY_N", 78), ("KEY_O", 79), ("KEY_P", 80), ("KEY_Q", 81), ("KEY_R", 82),
            ("KEY_S", 83), ("KEY_T", 84), ("KEY_U", 85), ("KEY_V", 86), ("KEY_W", 87),
            ("KEY_X", 88), ("KEY_Y", 89), ("KEY_Z", 90), ("NUM_0", 96), ("NUM_1", 97),
            ("NUM_2", 98), ("NUM_3", 99), ("NUM_4", 100), ("NUM_5", 101), ("NUM_6", 102),
            ("NUM_7", 103), ("NUM_8", 104), ("NUM_9", 105), ("NUM_MULTIPLY", 106), ("NUM_PLUS", 107),
            ("NUM_SUBTRACT", 109), ("NUM_DECIMAL", 110), ("NUM_DIVIDE", 111), ("F1", 112), ("F2", 113),
            ("F3", 114), ("F4", 115), ("F5", 116), ("F6", 117), ("F7", 118),
            ("F8", 119), ("F9", 120), ("F10", 121), ("F11", 122), ("F12", 123),
            ("NUM_LOCK", 144), ("SCROLL_LOCK", 145), ("SEMICOLON", 186), ("EQUAL", 187), ("COMMA", 188),
            ("DASH", 189), ("PERIOD", 190), ("SLASH", 191), ("BACK_QUOTE", 192), ("BRACKET_LEFT", 219),
            ("BACKSLASH", 220), ("BRACKET_RIGHT", 221), ("QUOTE", 222), ("SHIFT_RIGHT", 2000), ("CTRL_RIGHT", 2001),
            ("ALT_RIGHT", 2002), ("NUM_ENTER", 2003),
            }) {
                codes.Add(name, code);
                codes.Add(code.ToString(System.Globalization.CultureInfo.InvariantCulture), name);
            }
            return codes;
        }
    }
}
