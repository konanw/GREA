"""The documentation site: pages, links and publishing. scripts/build_site.py builds the real site in its own CI job."""
import json
from pathlib import Path
import re
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import build_site
import site_pages

SITE = {
    'origin': 'https://docs.example', 'base': '/X', 'repository': 'https://github.com/o/r', 'branch': 'main',
    'menu': [{'label': ['开始', 'Start'], 'pages': [
        {'slug': 'start', 'zh': 'docs/a.md', 'en': 'docs/en/a.md'},
        {'slug': 'one', 'zh': 'README.zh-CN.md', 'en': 'README.md', 'sections': [['第一节'], ['One']]},
        {'slug': 'notes', 'zh': 'docs/注.md', 'label': ['注', 'Notes']},
    ]}],
}
FILES = {
    'README.zh-CN.md': '# 名\n\n## 第一节\n\n正文\n\n### 细节\n\n文\n\n## 第二节\n', 'README.md': '# Name\n\n## One\n\nText\n\n### Detail\n\ntext\n\n## Two\n',
    'docs/a.md': '# 甲\n\n[English](en/a.md) | 简体中文\n\n{}\n', 'docs/en/a.md': '# A\n\nEnglish | [简体中文](../a.md)\n\n{}\n',
    'docs/注.md': '# 注\n\n## 段\n', 'tool.py': '',
}


def site(folder, zh='', en=''):
    for name, text in FILES.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text.replace('{}', en if '/en/' in name else zh), encoding='utf-8', newline='\n')
    return build_site.Site(folder, SITE)


def test_every_document_is_on_the_site_and_every_page_has_a_document(tmp_path):
    pages = site_pages.pages(site_pages.load(ROOT))
    listed = {page[language] for page in pages for language in ('zh', 'en') if language in page}
    assert {p.relative_to(ROOT).as_posix() for p in (ROOT / 'docs').rglob('*.md')} <= listed
    slugs = [page['slug'] for page in pages]
    assert len(set(slugs)) == len(slugs) and all(re.fullmatch(r'[a-z0-9/-]*', slug) for slug in slugs)
    written = build_site.Site(ROOT).write(tmp_path / 'out')     # Fails when a link, a heading or a section is missing.
    assert written['pages'] == len(list((tmp_path / 'out/src/content/docs').rglob('*.md')))
    commands = (tmp_path / 'out/src/content/docs/en/commands/qa.md').read_text(encoding='utf-8')
    assert '## steps-check' in commands and '`--scenarios`' in commands


@pytest.mark.parametrize('link, zh, en', [
    ('[t](en/a.md)', '[t](/X/en/start/)', None),
    ('[t](../README.zh-CN.md#第一节)', '[t](/X/one/)', None),               # The heading became the title of the page.
    ('[t](../README.zh-CN.md#细节)', '[t](/X/one/#细节)', None),
    ('[t](../README.zh-CN.md#第二节)', '[t](https://github.com/o/r/blob/main/README.zh-CN.md#第二节)', None),    # A section that is not on the site.
    ('[t](注.md#段)', '[t](/X/notes/#段)', None),
    (None, None, ('[t](../注.md#段)', '[t](/X/en/notes/#段)')),               # Chinese only, shown under both languages.
    ('[t](../tool.py)', '[t](https://github.com/o/r/blob/main/tool.py)', None),
    ('[`t`](../docs)', '[`t`](https://github.com/o/r/tree/main/docs)', None),
    ('[t](https://a.example/b)', '[t](https://a.example/b)', None),
    ('`[t](no.md)`', '`[t](no.md)`', None),
    ('```md\n[t](no.md)\n```', '```md\n[t](no.md)\n```', None),
])
def test_links_lead_to_pages_or_to_the_repository(tmp_path, link, zh, en):
    if en:
        assert site(tmp_path, en=en[0]).page(SITE['menu'][0]['pages'][0], 'en').rstrip().endswith(en[1])
    else:
        text = site(tmp_path, zh=link).page(SITE['menu'][0]['pages'][0], 'zh')
        assert text.rstrip().endswith(zh) and 'English' not in text and 'title: "甲"' in text


@pytest.mark.parametrize('link', ['missing.md', '注.md#没有', '../README.zh-CN.md#没有', '../../outside.md'])
def test_a_broken_link_stops_the_build(tmp_path, link):
    with pytest.raises(build_site.SiteError):
        site(tmp_path, zh=f'[t]({link})').page(SITE['menu'][0]['pages'][0], 'zh')


def test_sections_become_pages_and_a_new_section_must_be_listed(tmp_path):
    split = json.loads(json.dumps(SITE))
    split['menu'][0]['pages'][1:2] = [dict(slug=slug, zh='README.zh-CN.md', en='README.md', sections=[[zh], [en]], split=True)
                                      for slug, zh, en in (('one', '第一节', 'One'), ('two', '第二节', 'Two'))]
    site(tmp_path)
    page = build_site.Site(tmp_path, split).page(split['menu'][0]['pages'][1], 'zh')
    assert 'title: "第一节"' in page and '\n## 细节' in page and '第二节' not in page
    (tmp_path / 'README.zh-CN.md').write_text(FILES['README.zh-CN.md'] + '\n## 第三节\n', encoding='utf-8')
    with pytest.raises(build_site.SiteError, match='README.zh-CN.md'):
        build_site.Site(tmp_path, split)


def test_only_registered_pictures_are_published(tmp_path):
    (tmp_path / 'scripts').mkdir()
    (tmp_path / 'scripts/self-made-images.json').write_text('{}', encoding='utf-8')
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'docs/p.png').write_bytes(b'')
    shutil.copytree(ROOT / 'website/src', tmp_path / 'website/src')
    made = site(tmp_path, zh='![p](p.png)')
    made.site = dict(SITE, commands_in_english=site_pages.load(ROOT)['commands_in_english'])
    with pytest.raises(build_site.SiteError, match='p.png'):
        made.write(tmp_path / 'out')


@pytest.mark.parametrize('body, code', [
    ('<a href="/X/b/">', None), ('<a href="/X/b/#h">', None), ('<a href="#top">', None), ('<a href="https://github.com/o/r/blob/main/tool.py">', None),
    ('<a href="https://a.example/">', None), ('<img src="/X/b/index.html">', None),
    ('<a href="/X/c/">', 'missing_page'), ('<a href="/b/">', 'missing_page'), ('<a href="/X/b/#no">', 'missing_heading'), ('<a href="#no">', 'missing_heading'),
    ('<a href="https://github.com/o/r/blob/main/no.py">', 'missing_repository_file'),
    ('<script src="https://a.example/x.js"></script>', 'loads_from_another_site'), ('<link rel="stylesheet" href="//a.example/x.css">', 'loads_from_another_site'),
    ('<img srcset="/X/b/ 1x, https://a.example/x.png 2x">', 'loads_from_another_site'),
])
def test_the_finished_pages_are_checked(tmp_path, body, code):
    site(tmp_path)
    (tmp_path / 'dist/b').mkdir(parents=True)
    (tmp_path / 'dist/index.html').write_text(f'<p id="top">{body}', encoding='utf-8')
    (tmp_path / 'dist/b/index.html').write_text('<h2 id="h">', encoding='utf-8')
    result = build_site.check(tmp_path / 'dist', tmp_path, SITE)
    assert [row['code'] for row in result['errors']] == ([code] if code else [])


def test_a_font_from_another_site_is_reported(tmp_path):
    site(tmp_path)
    (tmp_path / 'dist').mkdir()
    (tmp_path / 'dist/index.html').write_text('', encoding='utf-8')
    (tmp_path / 'dist/x.css').write_text('@font-face{src:url("https://fonts.example/a.woff2")} b{background:url(/X/a.png)}', encoding='utf-8')
    assert [row['code'] for row in build_site.check(tmp_path / 'dist', tmp_path, SITE)['errors']] == ['loads_from_another_site']


def test_packages_and_actions_are_locked_and_publishing_waits_for_pages():
    package = json.loads((ROOT / 'website/package.json').read_text(encoding='utf-8'))
    lock = json.loads((ROOT / 'website/package-lock.json').read_text(encoding='utf-8'))
    assert lock['packages']['']['dependencies'] == package['dependencies']
    assert all(re.fullmatch(r'\d+\.\d+\.\d+', version) for version in package['dependencies'].values())
    assert all(row['resolved'].startswith('https://registry.npmjs.org/') and row['integrity'] for name, row in lock['packages'].items() if name)
    workflow = (ROOT / '.github/workflows/pages.yml').read_text(encoding='utf-8')
    assert all(re.search(r'@[0-9a-f]{40}\b', line) for line in workflow.splitlines() if 'uses:' in line)
    assert 'has_pages' in workflow and '\npermissions: {}\n' in workflow and workflow.count(': write') == 2
