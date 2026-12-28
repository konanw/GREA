#!/usr/bin/env python3
"""Ask the public OSV database for known vulnerabilities of every locked dependency (needs the network).

Read are uv.lock, the package-lock.json and go.mod files, and the Go version that GREA installs and builds server images with.
Only package names and versions are sent. A finding has to be fixed by an update, or accepted with a reason in
scripts/accepted-vulnerabilities.json. Exit code 0: nothing open; 1: open findings or an acceptance nobody needs; 2: OSV did not answer.
Other tools of providers.lock.json are not checked: OSV has no entries for them.
"""
import json
import re
import subprocess
import sys
import tomllib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACCEPTED = 'scripts/accepted-vulnerabilities.json'
API = 'https://api.osv.dev/v1/'
REQUIREMENT = re.compile(r'^\s*(?:require\s+)?([\w.-]+\.[\w-]+(?:/[\w.~-]+)+)\s+v(\S+)', re.M)
IMAGE = re.compile(r'^FROM golang:(\d+\.\d+\.\d+)[-@\s]', re.M)
OWN = 'github.com/konanw/GREA/'
BATCH = 500


def locked(root, files):
    """{(ecosystem, name, version): files that lock it}"""
    found = {}

    def add(ecosystem, name, version, file):
        found.setdefault((ecosystem, name, version), set()).add(file)

    for file in files:
        name, text = file.rsplit('/', 1)[-1], lambda file=file: (root / file).read_text(encoding='utf-8')
        if name == 'uv.lock':
            for row in tomllib.loads(text())['package']:
                if 'registry' in row.get('source', {}):
                    add('PyPI', row['name'], row['version'], file)
        elif name == 'package-lock.json':
            for place, row in json.loads(text()).get('packages', {}).items():
                if place and row.get('version'):
                    add('npm', row.get('name') or place.rsplit('node_modules/', 1)[-1], row['version'], file)
        elif name == 'go.mod':
            for module, version in REQUIREMENT.findall(text()):
                if not module.startswith(OWN):
                    add('Go', module, version, file)
        elif name == 'Dockerfile.tmpl' and 'FROM golang' in text():
            versions = IMAGE.findall(text())
            if not versions:
                raise ValueError(f'{file}: name the full Go version of the image, for example golang:1.26.12-alpine')
            for version in versions:
                add('Go', 'stdlib', version, file)
        elif file == 'providers.lock.json':
            for row in json.loads(text())['providers']:
                if row['tool_id'] == 'go':
                    add('Go', 'stdlib', row['version'], file)
    return found


def ask(path, body=None):
    request = urllib.request.Request(API + path, json.dumps(body).encode() if body else None,
                                     {'Content-Type': 'application/json', 'User-Agent': 'dependency-check'})
    with urllib.request.urlopen(request, timeout=40) as answer:
        return json.load(answer)


def vulnerabilities(packages, ask=ask):
    """[(package, vulnerability id)]"""
    rows, waiting = [], [(package, None) for package in packages]
    while waiting:
        part, waiting = waiting[:BATCH], waiting[BATCH:]
        queries = [dict(package=dict(ecosystem=package[0], name=package[1]), version=package[2], **({'page_token': token} if token else {})) for package, token in part]
        answers = ask('querybatch', dict(queries=queries))['results']
        if len(answers) != len(part):
            raise ValueError('OSV answered another number of queries')
        for (package, _), answer in zip(part, answers):
            rows += [(package, row['id']) for row in answer.get('vulns') or ()]
            if answer.get('next_page_token'):
                waiting.append((package, answer['next_page_token']))
    return sorted(set(rows))


def describe(package, ident, ask=ask):
    row = ask('vulns/' + ident)
    fixed = sorted({event['fixed'] for part in row.get('affected', ()) if part.get('package', {}).get('name') == package[1]
                    for span in part.get('ranges', ()) if span.get('type') != 'GIT' for event in span.get('events', ()) if 'fixed' in event})
    return dict(id=ident, aliases=row.get('aliases', []), severity=row.get('database_specific', {}).get('severity'), summary=row.get('summary', ''), fixed=fixed)


def check(root, files, ask=ask):
    packages = locked(root, files)
    if not packages:
        raise ValueError('No locked dependency was found')
    accepted = json.loads((root / ACCEPTED).read_text(encoding='utf-8'))['accepted']
    for row in accepted:
        if set(row) != {'package', 'version', 'ids', 'reason'} or not row['ids'] or not str(row['reason']).strip():
            raise ValueError(f'{ACCEPTED}: every entry needs package, version, ids and a reason')
    allowed = {(row['package'], row['version'], ident) for row in accepted for ident in row['ids']}
    found = vulnerabilities(packages, ask)
    seen = {(package[1], package[2], ident) for package, ident in found}
    open_rows = [(package, ident) for package, ident in found if (package[1], package[2], ident) not in allowed]
    with ThreadPoolExecutor(8) as pool:
        details = list(pool.map(lambda row: describe(*row, ask), open_rows))
    findings = {}
    for (package, _), row in zip(open_rows, details):
        findings.setdefault(package, []).append(row)
    unused = sorted(allowed - seen)
    return dict(ok=not findings and not unused, packages=len(packages), accepted=len(allowed & seen), acceptedButNotFound=[' '.join(row) for row in unused],
                findings=[dict(ecosystem=package[0], package=package[1], version=package[2], files=sorted(packages[package]), vulnerabilities=rows)
                          for package, rows in sorted(findings.items())])


def main():
    files = subprocess.check_output(['git', '-C', str(ROOT), 'ls-files', '-z'], text=True).split('\0')[:-1]
    try:
        result = check(ROOT, files)
    except OSError as error:
        print(json.dumps(dict(ok=False, status='not_checked', error=str(error)), ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
