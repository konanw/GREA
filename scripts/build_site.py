#!/usr/bin/env python3
"""Build the documentation site from the Markdown files in the repository.

    uv run python scripts/build_site.py            build into website/dist and check every link
    uv run python scripts/build_site.py --serve    the same, then show it at http://localhost:4321/GREA/

The Markdown files stay the only source and stay readable on GitHub. website/pages.json lists the pages and their
addresses. This script copies the files into website/.generated, points their links to the pages of the site, or to
GitHub for files that are not on it, and writes the command reference from the command definitions. Nothing it writes is
committed. It needs Node.js 22.23 or newer; the first run downloads the packages locked in website/package-lock.json.
"""
import argparse
from functools import partial
import hashlib
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import sys
from urllib.parse import quote, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
import site_pages

LANGUAGES = ('zh', 'en')
SWITCH = re.compile(r'^(?:\[English\]\([^)]*\) \| 简体中文|English \| \[简体中文\]\([^)]*\))$', re.M)
FENCE = re.compile(r'^( *)(```|~~~).*?^\1\2 *$', re.S | re.M)
LINK = re.compile(r'(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\((<[^>]+>|[^\s)]+)\)')

# Starlight has no Chinese text for these messages of the search box.
SEARCH_IN_CHINESE = {
    'pagefind.clear_search': '清除', 'pagefind.load_more': '更多结果', 'pagefind.search_label': '搜索本站', 'pagefind.zero_results': '没有找到“[SEARCH_TERM]”',
    'pagefind.many_results': '“[SEARCH_TERM]”：[COUNT] 页', 'pagefind.one_result': '“[SEARCH_TERM]”：[COUNT] 页',
    'pagefind.alt_search': '没有找到“[SEARCH_TERM]”，下面是“[DIFFERENT_TERM]”的结果', 'pagefind.search_suggestion': '没有找到“[SEARCH_TERM]”，可以试试：',
    'pagefind.searching': '正在搜索“[SEARCH_TERM]”…', 'heading.anchorLabel': '“{{title}}”一节',
}


class SiteError(Exception):
    pass


def outside_code(text, change):
    """Apply a change to the prose of a Markdown text, leaving code blocks and inline code alone."""
    parts, at = [], 0
    for block in FENCE.finditer(text):
        parts += [(text[at:block.start()], True), (block[0], False)]
        at = block.end()
    parts.append((text[at:], True))
    result = []
    for part, prose in parts:
        if prose:
            kept = []
            # A link text may contain inline code, so only code that stands outside a link is protected.
            hidden = re.sub(r'`[^`\n]+`', lambda m: kept.append(m[0]) or f'\0{len(kept) - 1}\0', part)
            part = re.sub('\0(\\d+)\0', lambda m: kept[int(m[1])], change(hidden))
        result.append(part)
    return ''.join(result)


def section(text, headings):
    """The parts of a document under the given second-level headings."""
    found = {}
    prose = FENCE.sub(lambda m: re.sub(r'[^\n]', ' ', m[0]), text)
    starts = [m.start() for m in re.finditer(r'^## ', prose, re.M)] + [len(text)]
    for start, end in zip(starts, starts[1:]):
        found[text[start:].split('\n', 1)[0][3:].strip()] = text[start:end].strip()
    missing = [name for name in headings if name not in found]
    if missing:
        raise SiteError(f'No heading {missing[0]!r}; update website/pages.json')
    return [found[name] for name in headings]


def names(text):
    """The second-level headings of a document."""
    return re.findall(r'^## (.+?) *$', FENCE.sub('', text), re.M)


def headings(text):
    from grea.features.system.check_skill import heading_ids
    return heading_ids(text)


class Site:
    def __init__(self, root=ROOT, site=None):
        self.root, self.site = Path(root), site or site_pages.load(root)
        self.pages = site_pages.pages(self.site)
        self.images = set()
        self.where = {}     # repository file -> [(language, page)]
        for page in self.pages:
            for language in LANGUAGES:
                if language in page:
                    self.where.setdefault(page[language], []).append((language, page))
        for name in {page[language] for page in self.pages if page.get('split') for language in LANGUAGES}:
            shown = [page['sections'][LANGUAGES.index(language)][0] for language, page in self.where[name]]
            if names(self.file(name)) != shown:
                raise SiteError(f'The sections of {name} changed; update website/pages.json')
        self.text = {(page['slug'], language): self.read(page, language)
                     for page in self.pages for language in LANGUAGES if language in page}

    def file(self, name):
        path = self.root / name
        if not path.is_file():
            raise SiteError(f'{name} is listed in website/pages.json but does not exist')
        return path.read_text(encoding='utf-8')

    def read(self, page, language):
        """(title, body) of one page, before its links are changed."""
        text = self.file(page[language])
        at = LANGUAGES.index(language)
        if 'sections' in page:
            parts = section(text, page['sections'][at])
            if len(parts) == 1:
                heading, _, body = parts[0].partition('\n')
                return page.get('title', [heading[3:].strip()] * 2)[at], re.sub(r'^##(#+ )', r'#\1', body, flags=re.M)
            return page['title'][at], '\n\n'.join(parts)
        match = re.match(r'# (.+)\n', text)
        if not match:
            raise SiteError(f'{page[language]} must start with a # heading')
        return match[1].strip(), SWITCH.sub('', text[match.end():], count=1)

    def address(self, slug, language, anchor=''):
        path = '/'.join(filter(None, (self.site['base'].strip('/'), 'en' if language == 'en' else '', slug)))
        return f'/{path}/' + (f'#{anchor}' if anchor else '')

    def target(self, source, language, link, image=False):
        """Where a link of a repository file leads on the site."""
        url = urlsplit(link.strip('<>'))
        if url.scheme or url.netloc:
            return link
        anchor = unquote(url.fragment)
        name = posixpath.normpath(posixpath.join(posixpath.dirname(source), unquote(url.path))) if url.path else source
        path = self.root / name
        if name.startswith('..') or not path.exists():
            raise SiteError(f'{source}: {link} does not exist')
        if image:
            self.images.add(name)
            return f"{self.site['base']}/images/{hashlib.sha256(name.encode()).hexdigest()[:8]}-{path.name}"
        for own, page in self.where.get(name, ()):
            shown = own if 'en' in page else language       # A page without an English version is shown in Chinese on both sides.
            _, body = self.text[page['slug'], own]
            if not anchor and ('sections' not in page or page.get('split')):
                return self.address(page['slug'], shown)
            if anchor and anchor in headings(body):
                return self.address(page['slug'], shown, anchor)
            if anchor and page.get('sections', [[], []])[LANGUAGES.index(own)][:1] and anchor in headings('## ' + page['sections'][LANGUAGES.index(own)][0]):
                return self.address(page['slug'], shown)    # The heading became the title of the page.
        if name in ('README.md', 'README.zh-CN.md') and not anchor:
            return self.address('', 'en' if name == 'README.md' else 'zh')
        if name in self.where and anchor and anchor not in headings(self.file(name)):
            raise SiteError(f'{source}: no heading for {link}')
        kind = 'tree' if path.is_dir() else 'blob'
        return f"{self.site['repository']}/{kind}/{self.site['branch']}/{quote(name)}" + (f'#{url.fragment}' if anchor else '')

    def rewrite(self, source, language, body):
        def change(prose):
            return LINK.sub(lambda m: f"{m[1]}[{change(m[2]) if '](' in m[2] else m[2]}]({self.target(source, language, m[3], bool(m[1]))})", prose)
        return outside_code(body, change)

    def page(self, page, language):
        title, body = self.text[page['slug'], language]
        body = self.rewrite(page[language], language, body).strip()
        fields = {'title': title, 'description': summary(body),
                  'editUrl': f"{self.site['repository']}/edit/{self.site['branch']}/{quote(page[language])}"}
        if page.get('home'):
            lead, _, body = body.partition('\n\n')
            zh = language == 'zh'
            fields.update(template='splash', hero={'title': title, 'tagline': plain(lead), 'image': {'html': picture(self, 'docs/images/cocos-shop-unity.png', title)},
                          'actions': [{'text': '快速开始' if zh else 'Quick start', 'link': self.address('quick-start', language), 'icon': 'right-arrow'},
                                      {'text': 'GitHub', 'link': self.site['repository'], 'icon': 'github', 'variant': 'minimal'}]})
        return front(fields) + body + '\n'

    def write(self, out):
        """Everything Astro needs, in a new directory."""
        out = Path(out)
        shutil.rmtree(out, ignore_errors=True)
        shutil.copytree(self.root / 'website/src', out / 'src')
        for page in self.pages:
            for language in LANGUAGES:
                if language in page:
                    self.put(out, page['slug'], language, self.page(page, language))
        commands = command_pages(self)
        for (slug, language), text in commands.items():
            self.put(out, slug, language, text)
        images = allowed_images(self.root)
        for name in sorted(self.images):
            if name not in images:
                raise SiteError(f'{name} is not in scripts/self-made-images.json')
            place = out / 'public/images' / f'{hashlib.sha256(name.encode()).hexdigest()[:8]}-{Path(name).name}'
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.root / name, place)
        write = out / 'src/content/i18n/zh-CN.json'
        write.parent.mkdir(parents=True, exist_ok=True)
        write.write_text(json.dumps(SEARCH_IN_CHINESE, ensure_ascii=False), encoding='utf-8')
        (out / 'src/assets').mkdir(exist_ok=True)
        for name in ('logo_light.svg', 'logo_dark.svg'):
            shutil.copyfile(self.root / 'plugin/assets' / name, out / 'src/assets' / name)
        (out / 'public').mkdir(exist_ok=True)
        shutil.copyfile(self.root / 'plugin/assets/icon.svg', out / 'public/favicon.svg')
        (out / 'site.json').write_text(json.dumps(dict({k: self.site[k] for k in ('origin', 'base', 'repository')}, sidebar=self.sidebar()),
                                                  ensure_ascii=False, indent=2), encoding='utf-8')
        return {'pages': len(self.text) + len(commands), 'images': len(self.images)}

    def put(self, out, slug, language, text):
        path = out / 'src/content/docs' / ('en' if language == 'en' else '') / (slug or 'index')
        path = path.with_name(path.name + '.md')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')

    def sidebar(self):
        menu = []
        for group in self.site['menu']:
            if group.get('commands'):
                items = [{'slug': 'commands', 'label': '常用命令和模块', 'translations': {'en': 'Common commands and modules'}}, *({'slug': f'commands/{name}', 'label': name} for name in modules())]
            else:
                items = [dict({'slug': page['slug'] or 'index'}, **({'label': page['label'][0], 'translations': {'en': page['label'][1]}} if 'label' in page else {}))
                         for page in group['pages']]
            menu.append({'label': group['label'][0], 'translations': {'en': group['label'][1]}, 'items': items, 'collapsed': bool(group.get('commands'))})
        return menu


def allowed_images(root):
    return set(json.loads((Path(root) / 'scripts/self-made-images.json').read_text(encoding='utf-8')))


def picture(site, name, alt):
    site.images.add(name)
    return f"<img src=\"{site.target('README.md', 'en', name, True)}\" alt=\"{alt}\" />"


def plain(text):
    text = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', text)
    return re.sub(r'[`*]|<[^>]+>', '', text).replace('\n', ' ').strip()


def summary(body):
    for block in re.split(r'\n\s*\n', FENCE.sub('', body)):
        if block.strip() and not re.match(r'\s*(?:[#|!>*+-]|\d+\.)', block):
            text = plain(block)
            return text if len(text) <= 160 else text[:159] + '…'
    return ''


def front(fields):
    """JSON is valid YAML, so titles need no quoting rules of their own."""
    return '---\n' + ''.join(f'{key}: {json.dumps(value, ensure_ascii=False)}\n' for key, value in fields.items() if value not in ('', None)) + '---\n\n'


# ---- command reference ----

def modules():
    from grea.features.catalog import MODULES
    return list(MODULES)


WORDS = {
    'zh': dict(title='命令参考', index='全部命令，按模块分页。每页由命令的定义自动生成，和 `grea commands <模块> <动作>` 显示的内容一致。',
               language='说明文字取自命令自己的帮助，大多是英文。', common='常用命令', task='任务', command='命令', use='用途', all='全部模块',
               module='模块', content='内容', count='命令数', name='参数', required='必填', default='默认值', help='说明', yes='是',
               one='至少要给出其中一个：', only='只能给出其中一个：', none='没有参数。', conditions='条件', inputs='输入产物', effects='会写入或改变什么', nextSteps='下一步',
               module_title='grea {} 命令', results='结果格式和退出码见[接口与结果说明]({})。', repeat='可以重复'),
    'en': dict(title='Command reference', index='Every command, one page per module. The pages are generated from the command definitions and show what `grea commands <module> <action>` prints.',
               language='', common='Common commands', task='Task', command='Command', use='Purpose', all='All modules',
               module='Module', content='Content', count='Commands', name='Option', required='Required', default='Default', help='Meaning', yes='yes',
               one='At least one of these is required: ', only='Only one of these can be given: ', none='No options.', conditions='Conditions', inputs='Input files', effects='What it writes or changes', nextSteps='Next steps',
               module_title='grea {} commands', results='For the result format and exit codes see [Interface and results]({}).', repeat='repeatable'),
}


def cell(text):
    """Text from a command definition as one table cell; nothing in it is markup."""
    text = re.sub(r'\s+', ' ', str(text)).strip()
    text = re.sub(r'([\\*_\[\]~`])', r'\\\1', text)
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('|', '\\|')


def code(text):
    return '`' + re.sub(r'\s+', ' ', str(text)).replace('|', '\\|') + '`'


def command_pages(site):
    from grea.commands.interface import inventory
    from grea.features.common_commands import COMMON
    data = inventory()
    english = site.site['commands_in_english']
    commands = {(c['module'], c['action']): c for c in data['commands']}
    absent = [name for name in data['modules'] if name not in english['modules']] + [task for task, _ in COMMON if task not in english['tasks']]
    if absent:
        raise SiteError(f'website/pages.json has no English text for {absent[0]}')
    result = {}
    for language in LANGUAGES:
        words, zh = WORDS[language], language == 'zh'

        def link(module, action=''):
            return site.address(f'commands/{module}', language, action)
        described = (lambda name: data['modules'][name]) if zh else english['modules'].__getitem__
        lines = [words['index'] + ' ' + words['results'].format(site.address('interface', language)), '', words['language'], '', '## ' + words['common'], '']
        for task, entries in COMMON:
            lines += [f"### {task if zh else english['tasks'][task]}", '', f"| {words['command']} | {words['use']} |", '| --- | --- |']
            lines += [f'| [`grea {module} {action}`]({link(module, action)}) | {cell(text if zh else commands[module, action]["description"]) or "—"} |'
                      for module, action, text in entries] + ['']
        lines += ['## ' + words['all'], '', f"| {words['module']} | {words['content']} | {words['count']} |", '| --- | --- | --- |']
        lines += [f"| [`{name}`]({link(name)}) | {cell(described(name))} | {sum(c['module'] == name for c in data['commands'])} |" for name in data['modules']]
        result['commands', language] = front({'title': words['title'], 'editUrl': False}) + '\n'.join(lines) + '\n'
        for name in data['modules']:
            lines = [cell(described(name)[:1].upper() + described(name)[1:]) + ('。' if zh else '.') + (words['language'] if zh else ''), '']
            for command in (c for c in data['commands'] if c['module'] == name):
                lines += [f"## {command['action']}", '']
                if command['description']:
                    lines += [cell(command['description']), '']
                lines += ['```text', re.sub(r'^usage: ', '', command['usage']).strip(), '```', '']
                if command['parameters']:
                    lines += [f"| {words['name']} | {words['required']} | {words['default']} | {words['help']} |", '| --- | --- | --- | --- |']
                    for field in command['parameters']:
                        default = field.get('default')
                        help_text = cell(field.get('help') or '')
                        if field['repeatable']:
                            help_text = f"{help_text} ({words['repeat']})".strip()
                        lines.append(f"| {', '.join(map(code, field['flags'])) or code(field['name'])} | {words['yes'] if field['required'] else ''} | "
                                     f"{code(default) if default not in (None, False, [], '') else ''} | {help_text} |")
                    lines.append('')
                else:
                    lines += [words['none'], '']
                for group in command['exclusiveGroups']:
                    flags = ', '.join(code(next((s for s in p['flags'] if s.startswith('--')), p['name'])) for p in command['parameters'] if p['dest'] in group['options'])
                    lines += [(words['one'] if group['required'] else words['only']) + flags, '']
                for key in ('conditions', 'inputs', 'effects', 'nextSteps'):
                    if command.get(key):
                        lines += [f'**{words[key]}**', '', *(f'- {cell(entry)}' for entry in command[key]), '']
            result[f'commands/{name}', language] = front({'title': words['module_title'].format(name), 'description': plain(described(name)), 'editUrl': False}) + '\n'.join(lines) + '\n'
    return result


# ---- the finished site ----

class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.ids, self.loads = [], set(), []

    def handle_starttag(self, tag, attributes):
        values = dict(attributes)
        if values.get('id'):
            self.ids.add(values['id'])
        if tag == 'a' and values.get('href'):
            self.links.append(values['href'])
        elif tag == 'link' and values.get('rel') not in ('canonical', 'alternate', 'sitemap'):
            self.loads.append(values.get('href', ''))
        elif tag in ('img', 'script', 'iframe', 'source', 'video', 'audio'):
            self.loads += filter(None, [values.get('src'), *(part.split()[0] for part in (values.get('srcset') or '').split(',') if part.strip())])


def check(dist, root=ROOT, site=None):
    """Every link of the built pages: pages and headings on the site, and files of this repository on GitHub. Other sites are not visited."""
    dist, root, site = Path(dist), Path(root), site or site_pages.load(root)
    base, repository = site['base'] + '/', site['repository'] + '/'
    pages, errors, links = {}, [], 0
    for path in dist.rglob('*.html'):
        page = pages[path.relative_to(dist).as_posix()] = Page()
        page.feed(path.read_text(encoding='utf-8'))

    def file(address):
        name = unquote(urlsplit(address).path)[len(base):]
        return name + 'index.html' if not name or name.endswith('/') else name
    for name, page in pages.items():
        for address in page.links + page.loads:
            url = urlsplit(address)
            if url.scheme in ('mailto', 'data'):
                continue
            links += 1
            if url.scheme or url.netloc:
                if address in page.loads:
                    errors.append({'page': name, 'link': address, 'code': 'loads_from_another_site'})
                match = re.match(re.escape(repository) + r'(?:blob|tree|edit)/' + re.escape(site['branch']) + '/([^#?]+)', address)
                if match and not (root / unquote(match[1])).exists():
                    errors.append({'page': name, 'link': address, 'code': 'missing_repository_file'})
            elif not url.path:
                if url.fragment and url.fragment != '_top' and unquote(url.fragment) not in page.ids:
                    errors.append({'page': name, 'link': address, 'code': 'missing_heading'})
            elif not address.startswith(base) or not (dist / file(address)).is_file():
                errors.append({'page': name, 'link': address, 'code': 'missing_page'})
            elif url.fragment and unquote(url.fragment) not in pages.get(file(address), page).ids:
                errors.append({'page': name, 'link': address, 'code': 'missing_heading'})
    for path in dist.rglob('*.css'):
        errors += [{'page': path.relative_to(dist).as_posix(), 'link': found, 'code': 'loads_from_another_site'}
                   for found in re.findall(r'(?:url\(|@import)\s*["\']?((?:https?:)?//[^"\')\s]+)', path.read_text(encoding='utf-8'))]
    return {'ok': bool(pages) and not errors, 'pages': len(pages), 'links': links, 'errors': errors}


def run(arguments, folder):
    program = shutil.which(arguments[0])
    if not program:
        raise SiteError(f'{arguments[0]} was not found; install Node.js 22.23 or newer')
    done = subprocess.run([program, *arguments[1:]], cwd=folder, capture_output=True, text=True, encoding='utf-8', errors='replace',
                          env={**os.environ, 'ASTRO_TELEMETRY_DISABLED': '1', 'NO_COLOR': '1'})
    if done.returncode:
        raise SiteError(f"{' '.join(arguments)} failed:\n{(done.stdout + done.stderr)[-4000:]}")


def build(root=ROOT):
    folder = Path(root) / 'website'
    written = Site(root).write(folder / '.generated')
    # The packages are installed again only when the lock file changed. Their install scripts do not run.
    lock, mark = (folder / 'package-lock.json').read_bytes(), folder / 'node_modules/.installed-lock'
    digest = hashlib.sha256(lock).hexdigest()
    if not mark.is_file() or mark.read_text(encoding='utf-8') != digest:
        run(['npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'], folder)
        mark.write_text(digest, encoding='utf-8')
    shutil.rmtree(folder / 'dist', ignore_errors=True)
    # Astro keeps rendered pages by content; the links in them depend on other pages too.
    run(['node', 'node_modules/astro/bin/astro.mjs', 'build', '--force'], folder)
    return written, check(folder / 'dist', root)


class Preview(SimpleHTTPRequestHandler):
    base = '/GREA/'

    def do_GET(self):
        if urlsplit(self.path).path in ('/', self.base.rstrip('/')):
            self.send_response(302)
            self.send_header('Location', self.base)
            self.end_headers()
        else:
            super().do_GET()

    def translate_path(self, path):
        path = urlsplit(path).path
        return super().translate_path('/' + path[len(self.base):] if path.startswith(self.base) else '/not-found')

    def log_message(self, *_):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--serve', action='store_true', help='Show the site on this computer after building it')
    parser.add_argument('--port', type=int, default=4321, help='Port for --serve (default 4321)')
    args = parser.parse_args()
    try:
        written, result = build()
    except SiteError as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(dict(result, sources=written, output='website/dist'), ensure_ascii=False, indent=2), flush=True)
    if args.serve and result['pages']:
        with ThreadingHTTPServer(('127.0.0.1', args.port), partial(Preview, directory=str(ROOT / 'website/dist'))) as server:
            print(f'http://localhost:{args.port}{Preview.base}  (Ctrl+C to stop)', flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
