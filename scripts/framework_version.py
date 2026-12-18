#!/usr/bin/env python3
"""Version of the Go server framework module: record it for a release and compare it with the sources and tags.

Without options: check the record, and that a tagged version was not given other content.
--write vX.Y.Z: record a new version with the checksum of the current sources (the commit the tag will name).
--release: require the recorded checksum to match the sources, and the tag to exist with the same content.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from grea.development import server_module as module  # noqa: E402


def _object(root, name):
    done = subprocess.run(['git', '-C', str(root), 'rev-parse', '--verify', '--quiet', name], capture_output=True, text=True)
    return done.stdout.strip() or None


def _versions(root):
    tags = subprocess.check_output(['git', '-C', str(root), 'tag', '--list', module.TAG_PREFIX + 'v*'], text=True).split()
    names = [t.removeprefix(module.TAG_PREFIX) for t in tags]
    return sorted((n for n in names if module.RELEASE.fullmatch(n)), key=_number)


def _number(version):
    return tuple(map(int, module.RELEASE.fullmatch(version).groups()))


def inspect(root=ROOT, release=False):
    """The recorded version, its tag and whether the sources are its released content."""
    source = Path(root) / 'tools/server-go/framework'
    record, found = module.read_record(source), module.identity(source)
    version, tag = record['version'], module.TAG_PREFIX + record['version']
    folder = 'tools/server-go/framework'
    tagged, current = _object(root, f'refs/tags/{tag}:{folder}'), _object(root, f'HEAD:{folder}')
    if tagged and record['sum'] is None:
        raise ValueError(f'{tag} exists, but {module.RECORD} records no checksum for it')
    if found['released'] and tagged and tagged != current:
        raise ValueError(f'{tag} holds other content than the sources recorded as {version}')
    if release and not found['released']:
        raise ValueError(f'The framework sources are not the recorded {version}; run scripts/framework_version.py --write vX.Y.Z '
                         'with the next version and commit the result')
    if release and not tagged:
        raise ValueError(f'Missing tag {tag} on the release commit')
    return dict(module=module.MODULE, version=version, tag=tag, sum=record['sum'], released=found['released'], tagged=bool(tagged))


def write(version, root=ROOT):
    source = Path(root) / 'tools/server-go/framework'
    if not module.RELEASE.fullmatch(version):
        raise ValueError('Use vX.Y.Z')
    published = _versions(root)
    if published and _number(version) <= _number(published[-1]):
        raise ValueError(f'{published[-1]} is already tagged; a version is never given new content, so use a higher one')
    if module.identity(source)['released'] and published and published[-1] == module.read_record(source)['version']:
        raise ValueError(f'The framework has not changed since {published[-1]}; keep that version')
    files = {name: (source / name).read_bytes() for name in module.source_files(source)}
    record = dict(schemaVersion=1, module=module.MODULE, version=version, sum=module.module_sums(files, version)[0])
    (source.parent / module.RECORD).write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8', newline='\n')
    module.read_record(source)
    return inspect(root)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--write', metavar='vX.Y.Z')
    p.add_argument('--release', action='store_true')
    a = p.parse_args(argv)
    try:
        result = write(a.write) if a.write else inspect(release=a.release)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
