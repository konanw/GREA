"""The list of pages on the documentation site: which Markdown file each page comes from, in which language."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = 'website/pages.json'


def load(root=ROOT):
    site = json.loads((Path(root) / PAGES).read_text(encoding='utf-8'))
    for group in site['menu']:
        rows = []
        for page in group.get('pages', ()):
            # A long document becomes one page for each of its second-level sections.
            rows += [dict(page['split'], slug=slug, sections=[[zh], [en]], split=True) for slug, zh, en in page['parts']] if 'split' in page else [page]
        if rows:
            group['pages'] = rows
    return site


def pages(site):
    return [page for group in site['menu'] for page in group.get('pages', ())]


def translated(root=ROOT):
    """Chinese original -> English document, for every page that exists in both languages."""
    return {page['zh']: page['en'] for page in pages(load(root)) if 'en' in page}
