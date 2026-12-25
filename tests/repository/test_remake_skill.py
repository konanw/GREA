"""grea-remake: every step says the same four things, has a template, and the example fills them all in."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / 'plugin/skills/grea-remake'
REFERENCES = SKILL / 'references'
EXAMPLE = ROOT / 'examples/remake-shop/二次开发'
DESIGN = ROOT / 'examples/remake-design'  # the shop has one plain window, so the design table and the comparison are filled in for a better looking game
PARTS = ['交什么', '用哪条命令', '没有就不往下走', '停下来问', '常返工']
TEMPLATES = sorted(path.stem.removesuffix('模板') for path in REFERENCES.glob('*模板.md'))
STATES = {'已确认', '待确认', '不适用', 'not_run'}


def steps(text):
    parts = re.split(r'^## (\d) (.+)$', text, flags=re.M)
    return [(int(number), body.split('\n## ')[0]) for number, body in zip(parts[1::3], parts[3::3])]


def tables(text):
    """Per heading, the header cells of each table and its rows."""
    found, heading, rows = {}, None, []
    for line in [*text.splitlines(), '']:
        if line.startswith('#'):
            heading = line.lstrip('# ')
        elif line.startswith('|'):
            rows.append([cell.strip() for cell in line.strip('|').split('|')])
        elif rows:
            found[heading] = (rows[0], rows[2:])
            rows = []
    return found


def problems(template, filled):
    """What keeps a filled-in table from being usable: a missing table, other columns, nothing in it, an unknown state."""
    wrong = []
    have = tables(filled)
    for heading, (columns, _) in tables(template.split('\n---\n', 1)[1]).items():
        if heading not in have:
            wrong.append(f'没有“{heading}”')
            continue
        header, rows = have[heading]
        if header != columns:
            wrong.append(f'“{heading}”的列和模板不同')
        elif not any(any(row) for row in rows):
            wrong.append(f'“{heading}”是空的')
        elif '状态' in columns and columns[-1] == '状态':
            wrong += [f'“{heading}”的状态写了“{row[-1]}”' for row in rows if row[-1] not in STATES]
        if '状态' in columns and '谁、哪天确认' in columns:
            place = columns.index('状态')
            wrong += [f'“{row[0]}”写了已确认，没有写谁确认' for row in rows if row[place] == '已确认' and not row[place + 1]]
    return wrong


def test_nine_steps_each_say_the_same_things():
    text = (REFERENCES / '二次开发九步.md').read_text(encoding='utf-8')
    found = steps(text)
    assert [number for number, _ in found] == list(range(1, 10))
    for number, body in found:
        assert re.findall(r'^- \*\*(.+?)\*\*：', body, flags=re.M) == PARTS, number
        assert re.search(r'\]\([^)]*模板\.md', body), f'step {number} names no template'


def test_the_entry_leads_to_every_step_and_template():
    text = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
    assert [int(number) for number in re.findall(r'^\| \[(\d) ', text, flags=re.M)] == list(range(1, 10))
    for name in TEMPLATES:
        assert f'references/{name}模板.md' in text, name
    choice = text.index('## 一句话有两种做法')
    assert choice < text.index('## 现在在哪一步'), 'asking the user comes before the steps'
    assert tables(text)['一句话有两种做法，先写成两种结果让用户选'][0] == ['用户说', '结果一', '结果二']


@pytest.mark.parametrize('name', TEMPLATES)
def test_the_example_fills_in_every_template(name):
    template = (REFERENCES / f'{name}模板.md').read_text(encoding='utf-8')
    folder = DESIGN if name in ('页面设计表', '对照记录') else EXAMPLE
    assert problems(template, (folder / f'{name}.md').read_text(encoding='utf-8')) == []


def test_a_careless_copy_is_noticed():
    template = (REFERENCES / '目标与术语表模板.md').read_text(encoding='utf-8')
    good = (EXAMPLE / '目标与术语表.md').read_text(encoding='utf-8')
    assert problems(template, template.split('\n---\n', 1)[1]), 'an empty template is not a product'
    assert problems(template, good.replace('## 术语\n', '## 名词\n'))
    assert problems(template, good.replace('| 词 | 指什么 | 不是指什么 |', '| 词 | 指什么 |'))
    sure = good.replace('| 待确认 | 示例没有真人确认 |', '| 已确认 | |', 1)
    assert sure != good and problems(template, sure), 'nobody is named'
    template = (REFERENCES / '发布和退回清单模板.md').read_text(encoding='utf-8')
    good = (EXAMPLE / '发布和退回清单.md').read_text(encoding='utf-8')
    vague = good.replace('| 没有上传 | not_run |', '| 没有上传 | 应该没问题 |')
    assert vague != good and problems(template, vague)
