import unittest

from grea.recovery.fairygui.texts import converted, filled, from_html, from_ubb


class TextTests(unittest.TestCase):
    def test_ubb(self):
        cases = {
            "[b]a[/b][i]b[/i]": "<b>a</b><i>b</i>", "[color=#ff0000]x[/color] y": "<color=#ff0000>x</color> y", "[size=30]x": "<size=30>x</size>",
            r"\[b] [1] []": "[b] [1] []", "a < b": "a <noparse><</noparse> b", "[url=open]go[/url]": '<link="open"><color=#3A67CC><u>go</u></color></link>',
            "[align=right]x[/align]": '<align="right">x</align>', "[strike]x[/strike]": "<s>x</s>"}
        for source, expected in cases.items():
            with self.subTest(source):
                self.assertEqual(from_ubb(source), (expected, []))

    def test_tags_without_a_counterpart_are_named(self):
        self.assertEqual(from_ubb("a[img]ui://x[/img]b"), ("ab", ["img"]))
        self.assertEqual(from_ubb("[font=Arial]a[/font]"), ("a", ["font"]))
        self.assertEqual(from_ubb("[color=#f00,#0f0,#00f,#fff]a[/color]")[1], ["gradient"])

    def test_html(self):
        self.assertEqual(from_html("<font color='#fff' size='20'>a</font><br/>b &amp; c"), ("<color=#fff><size=20>a</size></color>\nb & c", []))
        self.assertEqual(from_html("<img src='x'/>a"), ("a", ["img"]))

    def test_variables(self):
        self.assertEqual(filled(r"{n=5} of {m} \{x}"), "5 of  {x}")
        self.assertEqual(converted("{n=5}<\r\n", "text", dict(variables=True)), ("5<\n", False, []))


if __name__ == "__main__":
    unittest.main()
