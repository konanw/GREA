#!/usr/bin/env python3
"""Audit staged bytes, without printing secret values. The only ignored file it reads is the local list of private names."""
import argparse
import hashlib
import ipaddress
import json
import os
import re
import subprocess
from pathlib import PurePosixPath
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from grea.brand_assets import validate_asset
from product_projection import included, internal_source, runtime_file


FORBIDDEN_PARTS = {'.private', '.git', '.venv', 'node_modules', '__pycache__',
                   '.cache', '.pytest_cache', 'snapshots', 'vendor', 'PackageCache'}
FORBIDDEN_SUFFIXES = {'.zip', '.tgz', '.gz', '.xz', '.dll', '.exe', '.dylib',
                      '.pdb', '.log', '.pyc', '.pfx', '.p12', '.key', '.keystore'}
# Binary files made for this project, pinned byte for byte: pictures, test bundles, and the sounds and font subset of the sample game (see
# THIRD_PARTY.md). Any other binary file, or a changed one, is still refused.
SELF_MADE_IMAGES = json.loads((Path(__file__).resolve().parent / 'self-made-images.json').read_text(encoding='utf-8'))
RULES = {
    'private_key': re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----'),
    'access_token': re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9_-]{30,})'),
    'credential_url': re.compile(r'https?://[^\s/:]+:[^\s/@]+@'),
    'local_home': re.compile(r'(?:/Users|/home)/[A-Za-z0-9._-]+/|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\'),
    'application_identity': re.compile(r'\bwx[0-9a-f]{16}\b|\bproject-\d{2}\b'),
    'lfs_pointer': re.compile(r'^version https://git-lfs.github.com/spec/v1$', re.M),
}


def inspect(path, data, mode='100644', *, bundle_runtime=False):
    """Return categories/line numbers, never matched bytes."""
    name = PurePosixPath(path)
    issues = []
    if internal_source(path) and not (bundle_runtime and runtime_file(path)):
        issues.append({'code': 'internal_implementation'})
    if mode in {'120000', '160000'}:
        issues.append({'code': 'symlink_or_submodule'})
    if (set(name.parts) & FORBIDDEN_PARTS or name.suffix.lower() in FORBIDDEN_SUFFIXES
            or name.name == '.env' or name.name.startswith('.env.') and name.name != '.env.example'):
        issues.append({'code': 'private_or_generated_path'})
    if len(data) > 2 * 1024 * 1024:
        issues.append({'code': 'oversized_source'})
    if (str(name).startswith('plugin/assets/') or str(name).startswith('plugin/skills/')) and name.suffix.lower() in ('.png','.svg'):
        try:
            if mode!='100644':raise ValueError('Brand assets must be non-executable regular files')
            validate_asset(str(name),data)
        except Exception:
            return issues+[{'code':'invalid_brand_asset'}]
        if name.suffix=='.png':return issues
    if not issues and SELF_MADE_IMAGES.get(str(name)) == hashlib.sha256(data).hexdigest():
        return issues
    try:
        text = data.decode('utf-8')
        if '\0' in text:
            raise UnicodeError('binary')
    except UnicodeError:
        return issues + [{'code': 'binary_not_allowed'}]
    for code, pattern in RULES.items():
        for match in pattern.finditer(text):
            issues.append({'code': code, 'line': text.count('\n', 0, match.start()) + 1})
    # Only RFC1918 addresses, not version numbers or loopback examples.
    for match in re.finditer(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])', text):
        try:
            address = ipaddress.IPv4Address(match[0])
        except ipaddress.AddressValueError:
            continue
        if any(address in ipaddress.ip_network(n) for n in ((167772160, 8), (2886729728, 12), (3232235520, 16))):
            issues.append({'code': 'private_network', 'line': text.count('\n', 0, match.start()) + 1})
    return issues


def private_terms(root):
    """Names of real games used for testing, kept on the maintainer's machine only. None when there is no list."""
    place = os.environ.get('GREA_PRIVATE_TERMS')
    if not place:
        # Every worktree shares the list of the main checkout.
        shared = subprocess.run(['git', '-C', str(root), 'rev-parse', '--path-format=absolute', '--git-common-dir'], capture_output=True, text=True)
        place = Path(shared.stdout.strip()).parent / '.private/private-terms.txt' if shared.returncode == 0 else None
    if not place or not Path(place).is_file():
        return None
    lines = (line.strip() for line in Path(place).read_text(encoding='utf-8').splitlines())
    terms = sorted({line for line in lines if line and not line.startswith('#')}, key=len, reverse=True)
    return re.compile('|'.join(map(re.escape, terms)), re.IGNORECASE) if terms else None


def unpublished_messages(root):
    """(commit, message) of every commit that no remote branch has yet."""
    done = subprocess.run(['git', '-C', str(root), 'log', 'HEAD', '--not', '--remotes', '--format=%H%x00%B%x01'], capture_output=True)
    for row in done.stdout.decode('utf-8', 'replace').split('\x01') if done.returncode == 0 else ():
        commit, _, message = row.strip().partition('\0')
        if commit:
            yield commit, message


def audit(root, *, scope="git"):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args])
    entries = git('ls-files', '--stage', '-z').split(b'\0')
    findings, total, size = [], 0, 0
    terms = private_terms(root)
    for entry in filter(None, entries):
        info, rawpath = entry.split(b'\t', 1)
        mode, oid, stage = info.decode().split()
        path = rawpath.decode('utf-8')
        if scope == 'plugin' and not included(path):
            continue
        if stage != '0':
            findings.append({'file': path, 'code': 'unmerged_index'})
            continue
        if mode == '160000':
            findings.append({'file': path, 'code': 'symlink_or_submodule'})
            continue
        data = git('cat-file', 'blob', oid)
        total += 1
        size += len(data)
        if terms:
            if terms.search(path):
                findings.append({'file': f'(path {total})', 'code': 'private_name'})
            text = data.decode('utf-8', 'replace')
            findings.extend({'file': path, 'code': 'private_name', 'line': text.count('\n', 0, match.start()) + 1} for match in terms.finditer(text))
        # The source repository includes the implementation. Its plugin projection keeps the narrower boundary.
        findings.extend(dict(file=path, **issue) for issue in inspect(path, data, mode)
                        if scope == 'plugin' or issue['code'] != 'internal_implementation')
    if terms and scope == 'git':
        findings.extend({'commit': commit[:12], 'code': 'private_name'} for commit, message in unpublished_messages(root) if terms.search(message))
    return {'ok': not findings, 'privateTerms': 'checked' if terms else 'no_list', 'scope': 'Git index bytes' if scope == 'git' else 'Public plugin projection of Git index bytes', 'files': total,
            'bytes': size, 'findings': findings,
            'limits': 'Pattern-based source gate, not proof that every secret or license issue is absent.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default='.')
    parser.add_argument('--scope', choices=('git','plugin'), default='git')
    args = parser.parse_args()
    result = audit(args.root, scope=args.scope)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result['ok'] else 1)
