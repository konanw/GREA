#!/usr/bin/env python3
"""Check that each English document follows its Chinese original.

Chinese is the reference. `translations.json` records the digest of the Chinese text that each English document was
last updated for, so a later change to the Chinese text is reported until the English text is reviewed. Commands, code
and the heading structure must match. The documents are those that website/pages.json lists in both languages. After updating the English text, run
this script with --update.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
RECORD = 'scripts/translations.json'
sys.path.insert(0, str(ROOT / 'scripts'))
import site_pages

PAIRS = site_pages.translated(ROOT)     # Every page of the documentation site that exists in both languages.
FENCE = re.compile(r'^( *)```(\w*)\n(.*?)^\1```', re.S | re.M)


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def structure(text):
    """What both languages must share: code, inline commands, heading levels and table sizes."""
    code = [(language, re.sub(r'<[^>\n]+>', '<>', body)) for _, language, body in FENCE.findall(text)
            if language != 'mermaid']
    prose = FENCE.sub('', text)
    return {
        'code': code,
        'commands': sorted(re.sub(r'<[^>\n]+>', '<>', c) for c in re.findall(r'`((?:uv run )?grea [^`\n]+|--[a-z][^`\n]*)`', prose)),
        'headings': [len(level) for level in re.findall(r'^(#+) ', prose, re.M)],
        'table_rows': len(re.findall(r'^\|', prose, re.M)),
    }


def check(root, pairs=None):
    root = Path(root)
    record = json.loads((root / RECORD).read_text(encoding='utf-8')) if (root / RECORD).is_file() else {}
    errors = []
    for original, translation in (PAIRS if pairs is None else pairs).items():
        if not (root / original).is_file() or not (root / translation).is_file():
            errors.append({'file': translation, 'code': 'missing_document'})
            continue
        source, target = ((root / name).read_text(encoding='utf-8') for name in (original, translation))
        if record.get(original) != digest(source):
            errors.append({'file': translation, 'code': 'translation_outdated', 'original': original,
                           'next': 'Update the English text, then run scripts/check_translations.py --update'})
        ours, theirs = structure(source), structure(target)
        for key, value in ours.items():
            if value != theirs[key]:
                errors.append({'file': translation, 'code': 'translation_mismatch', 'original': original, 'part': key})
    return {'ok': not errors, 'documents': len(PAIRS if pairs is None else pairs), 'errors': errors,
            'scope': 'Recorded original digest, code, commands and structure; wording still needs a reader.'}


def update(root):
    root = Path(root)
    record = {original: digest((root / original).read_text(encoding='utf-8')) for original in PAIRS}
    (root / RECORD).write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--update', action='store_true', help='Record that the English text matches the current Chinese text')
    if parser.parse_args().update:
        update(ROOT)
    result = check(ROOT)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result['ok'] else 1)
