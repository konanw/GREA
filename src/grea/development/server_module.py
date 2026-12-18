"""The GREA Go server framework as a Go module: its version, its checksum and an offline module proxy.

Projects import the framework from the GREA repository like any Go dependency. Released versions are the tags
tools/server-go/framework/vX.Y.Z. tools/server-go/framework-version.json records the version and the checksum of
its released content, and the release check compares both with the sources and the tag.

The Go module cache keeps one content per version, so sources that are not the recorded release never use its
version: they are offered as a pre-release named after their content (v0.1.0-dev.h<digest>). That version exists
only in the proxy a GREA installation writes; it cannot be downloaded from the repository.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from grea.host.acquisition import home, locked
from grea.host.provider_tools import executable_or_install, go_environment

MODULE = 'github.com/konanw/GREA/tools/server-go/framework'
TAG_PREFIX = 'tools/server-go/framework/'
RECORD = 'framework-version.json'
SUFFIXES = ('.go', '.proto', '.md', '.sh', '.mod', '.sum')
NAMES = ('LICENSE',)
RELEASE = re.compile(r'v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)')


def framework_root():
    root = Path(__file__).resolve().parents[3] / 'tools' / 'server-go' / 'framework'
    if not (root / 'go.mod').is_file():
        raise ValueError('The GREA server framework sources are not available in this installation')
    return root


def source_files(root):
    """Module-relative paths of the framework. Every tracked file has one of these names (tested), so files a
    checkout happens to contain besides them do not change the version."""
    return sorted(p.relative_to(root).as_posix() for p in root.rglob('*')
                  if p.is_file() and not p.is_symlink() and (p.name.endswith(SUFFIXES) or p.name in NAMES)
                  and not p.relative_to(root).as_posix().startswith('.'))


def _hash1(rows):
    """Go's "h1:" checksum over (name, content) pairs (golang.org/x/mod/sumdb/dirhash)."""
    listing = ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name, data in sorted(rows))
    return 'h1:' + base64.b64encode(hashlib.sha256(listing.encode()).digest()).decode()


def module_sums(files, version):
    """go.sum values of the module zip and of its go.mod."""
    return _hash1((f'{MODULE}@{version}/{name}', data) for name, data in files.items()), _hash1([('go.mod', files['go.mod'])])


def read_record(root):
    record = json.loads((root.parent / RECORD).read_text(encoding='utf-8'))
    version, checksum = record.get('version'), record.get('sum')
    if record.get('schemaVersion') != 1 or record.get('module') != MODULE or not RELEASE.fullmatch(version or ''):
        raise ValueError(f'{RECORD} needs schemaVersion 1, module {MODULE} and a version vX.Y.Z')
    if int(RELEASE.fullmatch(version)[1]) > 1:
        raise ValueError('Go requires a /vN module path from version 2 on; the framework path has none')
    if checksum is not None and not re.fullmatch(r'h1:[A-Za-z0-9+/]{43}=', checksum):
        raise ValueError(f'{RECORD}: sum is null until the release, then the h1: checksum of the module')
    return record


def identity(root=None):
    """Version and checksums of the framework sources in this installation."""
    root = Path(root) if root else framework_root()
    files = {name: (root / name).read_bytes() for name in source_files(root)}
    if f'module {MODULE}\n'.encode() not in files['go.mod']:
        raise ValueError('The framework go.mod does not name ' + MODULE)
    record = read_record(root)
    version = record['version']
    total, gomod = module_sums(files, version)
    released = record['sum'] is not None and record['sum'] == total
    if not released:
        major, minor, patch = map(int, RELEASE.fullmatch(version).groups())
        # After a release, changed sources lead to the next version.
        base = f'v{major}.{minor}.{patch + (record["sum"] is not None)}'
        version = base + '-dev.h' + hashlib.sha256(_hash1(files.items()).encode()).hexdigest()[:12]
        total, gomod = module_sums(files, version)
    return dict(module=MODULE, version=version, sum=total, goModSum=gomod, released=released, files=files)


def _escaped(module):
    return re.sub('[A-Z]', lambda m: '!' + m[0].lower(), module)


def write_proxy(folder, found):
    """Write one module version in the layout of a Go module proxy."""
    base = Path(folder) / _escaped(MODULE) / '@v'
    base.mkdir(parents=True)
    version = found['version']
    (base / 'list').write_text(version + '\n', encoding='utf-8', newline='\n')
    (base / f'{version}.info').write_text(json.dumps(dict(Version=version)), encoding='utf-8', newline='\n')
    (base / f'{version}.mod').write_bytes(found['files']['go.mod'])
    with zipfile.ZipFile(base / f'{version}.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(found['files'].items()):
            archive.writestr(zipfile.ZipInfo(f'{MODULE}@{version}/{name}', (1980, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)


def proxy(found=None):
    """Directory of the offline proxy for this installation's framework, written on first use."""
    found = found or identity()
    key = found['version'] + '-' + hashlib.sha256(found['sum'].encode()).hexdigest()[:12]
    target = home() / 'go-proxy' / key
    if not target.is_dir():
        with locked('go-proxy-' + key):
            if not target.is_dir():
                target.parent.mkdir(parents=True, exist_ok=True)
                staging = Path(tempfile.mkdtemp(prefix='.staging-', dir=target.parent))
                try:
                    write_proxy(staging, found)
                    os.replace(staging, target)
                finally:
                    shutil.rmtree(staging, ignore_errors=True)
    return target


def offline_environment(found=None, **values):
    """Go environment without network access. Modules come from the module cache; the framework of this
    installation also comes from its proxy. go.sum still decides whether a module's content is accepted."""
    return go_environment(**dict(dict(GOPROXY=proxy(found).as_uri() + ',off', GOSUMDB='off', GOPRIVATE='', GONOPROXY='none', GONOSUMDB='',
                                      GOVCS='*:off', GOTOOLCHAIN='local', GOWORK='off', GOFLAGS=''), **values))


def provide(version=None):
    """Put a framework version into the Go module cache, where plain Go commands find it, and describe it."""
    found = identity()
    version = version or found['version']
    with tempfile.TemporaryDirectory(prefix='grea-go-module-') as empty:
        done = subprocess.run([executable_or_install('go'), 'mod', 'download', '-json', f'{MODULE}@{version}'], cwd=empty,
                              env=offline_environment(found), capture_output=True, text=True, timeout=120)
    try:
        module = json.loads(done.stdout)
    except ValueError:
        module = {}
    if done.returncode or module.get('Error') or not module.get('Dir'):
        if version != found['version']:
            raise ValueError(f'This GREA carries framework {found["version"]}, and {version} is not in the Go module cache. '
                             f'Run `go mod download {MODULE}@{version}` with network access first, or omit --version')
        raise ValueError('Go could not read the framework module: ' + (module.get('Error') or done.stderr).strip()[-2000:])
    if version == found['version'] and (module['Sum'], module['GoModSum']) != (found['sum'], found['goModSum']):
        raise ValueError(f'The Go module cache holds different content for framework {version}; run `go clean -modcache` and retry')
    return dict(version=version, sum=module['Sum'], goModSum=module['GoModSum'], dir=Path(module['Dir']),
                released=found['released'] if version == found['version'] else bool(RELEASE.fullmatch(version)))
