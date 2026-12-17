"""Freeze symbol names and source references from a local copy of the official Creator 2.4 API."""
import argparse
import hashlib
import html
import json
import re
from pathlib import Path

BASE = 'https://docs.cocos.com/creator/2.4/api/en/'
SECTION = '<section class="normal markdown-section">'
SOURCE = re.compile(r'href="https://github\.com/cocos(?:-creator/engine|/cocos-engine)/blob/([a-f0-9]{40})/([^#"<>]+)#L\d+"')


def index(docs):
    pages = []
    revisions = set()
    digest = hashlib.sha256()
    for path in sorted(docs.glob('*/*.html')):
        rel = path.relative_to(docs).as_posix()
        body = path.read_bytes()
        digest.update(rel.encode() + b'\0' + hashlib.sha256(body).digest())
        content = body.decode().split(SECTION, 1)[1].split('</section>', 1)[0]
        title = re.search(r'<h2 [^>]*><code>([^<]+)</code> (Class|Module)', content)
        if not title:
            raise ValueError(f'Unknown Creator documentation page {rel}')
        name, kind = title.groups()
        parent = re.search(r'<p>Module: <a [^>]*>([^<]+)</a>', content)
        module = parent[1] if parent else ''
        if module in ('js', '_decorator'):
            module = 'cc.' + module
        owner = module + '.' + name if kind == 'Class' and module and not name.startswith(module + '.') else name
        if owner in ('js', '_decorator'):
            owner = 'cc.' + owner
        refs = sorted(set(SOURCE.findall(content)))
        revisions.update(rev for rev, _ in refs)
        row = dict(page=rel, owner=owner, sourceFiles=sorted({file for _, file in refs}))
        idx = content.partition('<h3 id="index">')[2].split('<h4', 1)[0]
        for group, items in re.findall(r'<h5 id="(methods|properties|events)">[^<]*</h5>\s*<ul>(.*?)</ul>', idx, re.S):
            row[group] = sorted({html.unescape(item) for item in re.findall(r'<li><a href="#[^"]+"><code>([^<]+)</code></a>', items)})
        pages.append(row)
    if not pages or not revisions:
        raise ValueError('Missing Creator documentation pages or source links')
    return dict(documentation=BASE, sourceRevisions=sorted(revisions), pagesSha256=digest.hexdigest(), pages=pages)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('docs', type=Path, help='Directory containing the official classes and modules HTML')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    data = index(args.docs)
    # One entry per owner keeps the complete reference compact and diffable.
    rows = data.pop('pages')
    text = json.dumps(data, indent=2, ensure_ascii=False)[:-2] + ',\n  "pages": [\n'
    text += ',\n'.join('    ' + json.dumps(row, ensure_ascii=False, separators=(',', ':')) for row in rows)
    args.output.write_text(text + '\n  ]\n}\n', encoding='utf-8', newline='\n')
