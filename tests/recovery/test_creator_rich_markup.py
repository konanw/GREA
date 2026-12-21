"""cc.RichText markup becomes markup that Unity's text components accept."""
from pathlib import Path

from recovery.code.js.test_code_draft_environment import compile_check

SOURCE = Path(__file__).resolve().parents[2] / 'src/grea/recovery/targets/CreatorRichMarkup.cs'

CASES = [
    # Any closing tag closes the tag opened last.
    ('<color=#0a2555>点击<color=#e02d2d>开始游戏</c>吧</c>', '<color=#0a2555>点击<color=#e02d2d>开始游戏</color>吧</color>'),
    ('<outline color=#000000 width=4><color=#ffffff>攻击力</c></outline>', '<color=#ffffff>攻击力</color>'),
    ('<size=30><b>大</b></size>一行<br/>二行', '<size=30><b>大</b></size>一行\n二行'),
    ('<color=#ff0000>没有收尾', '<color=#ff0000>没有收尾</color>'),
    ('<on click="open">链接</on><img src="icon"/> 3 &lt; 5', '链接 3 < 5'),
    ('1 < 2，没有标记', '1 < 2，没有标记'),
    ('', ''),
]


def test_rich_text_closes_every_tag_by_its_name(tmp_path):
    literal = lambda text: '"' + text.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'
    probe = 'public static class Probe { public static object Run() => new object[] { ' + ', '.join(
        f'Grea.CreatorRichMarkup.ToUnity({literal(source)})' for source, _ in CASES) + ' }; }'
    result = compile_check(tmp_path, {'Markup.cs': SOURCE.read_bytes(), 'Probe.cs': probe.encode()}, 'System', 'Probe.Run()')
    assert result == [expected for _, expected in CASES]


def test_an_outline_around_the_whole_text_is_read(tmp_path):
    sources = ['<outline color=#000000 width=4><color=#ffffff>攻击力</c>', '<color=#fff><outline width=2 color="#1a2b3c">攻</outline></c>',
               '普通<outline color=#000000 width=4>一段</outline>', '<color=#fff>没有</c>', '']
    probe = """public static class Probe { static object Read(string source) {
        bool found = Grea.CreatorRichMarkup.Outline(source, out var color, out var width); return found ? (object)(color + " " + (int)width) : false; }
        public static object Run() => new object[] { """ + ', '.join('Read("' + s.replace('"', '\\"') + '")' for s in sources) + ' }; }'
    result = compile_check(tmp_path, {'Markup.cs': SOURCE.read_bytes(), 'Probe.cs': probe.encode()}, 'System', 'Probe.Run()')
    assert result == ['#000000 4', '#1a2b3c 2', False, False, False]
