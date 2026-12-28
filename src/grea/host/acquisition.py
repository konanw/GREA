"""Install verified upstream files into a user-owned cache without writing to the project."""
from contextlib import contextmanager
import hashlib
import http.client
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

from grea.common import GreaError
from grea.host.files import file_lock
from grea.host.info import machine


def home():
    return Path(os.environ.get('GREA_TOOLS_HOME') or Path.home() / '.grea').expanduser().resolve()


def target():
    cpu = machine()
    return platform.system().lower() + '-' + {'amd64': 'x64', 'x86_64': 'x64', 'aarch64': 'arm64'}.get(cpu, cpu)


@contextmanager
def locked(key):
    locks = home() / 'locks'
    locks.mkdir(parents=True, exist_ok=True)
    path = locks / (key + '.lock')
    path.touch(exist_ok=True)
    with file_lock(path):
        yield


def transient(error):
    """Whether the same download can succeed a moment later: the connection failed, or the server was busy."""
    if isinstance(error, urllib.error.HTTPError):
        return error.code in (408, 425, 429) or error.code >= 500
    return isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException))


def download(url, part):
    """Write the file to ``part`` and return its SHA-256."""
    h, size = hashlib.sha256(), 0
    req = urllib.request.Request(url, headers={'User-Agent': 'grea-provider-installer'})
    with urllib.request.urlopen(req, timeout=90) as source, part.open('wb') as dst:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            h.update(chunk)
            size += len(chunk)
            dst.write(chunk)
        declared = getattr(source, 'headers', {}).get('Content-Length')
    if declared and size < int(declared):  # A connection that closes early ends the stream without an error.
        raise ConnectionError(f'The connection closed after {size} of {declared} bytes')
    return h.hexdigest()


def download_with_retries(url, part, waits=(2, 8)):
    for wait in (*waits, None):
        try:
            return download(url, part)
        except (OSError, http.client.HTTPException) as exc:
            if wait is None or not transient(exc):
                raise OSError(f'Cannot download {url}: {exc or type(exc).__name__}') from exc
            print(f'GREA: download failed ({exc or type(exc).__name__}), trying again in {wait} s: {url}', file=sys.stderr)
            time.sleep(wait)


def fetch(asset):
    url, expected = asset['url'], asset['sha256']
    cache = home() / 'downloads'
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / expected
    with locked(expected):
        if dest.is_file():
            h = hashlib.sha256()
            with dest.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    h.update(chunk)
            if h.hexdigest() == expected:
                return dest
            dest.unlink()
        if os.environ.get('GREA_OFFLINE') == '1':
            raise GreaError('PROVIDER_OFFLINE', 'Verified download is absent from the cache.', details={'url': url})
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            part = Path(tmp) / 'download'
            if download_with_retries(url, part) != expected:
                raise GreaError('PROVIDER_INTEGRITY', 'Upstream file differs from the locked SHA-256.', details={'url': url})
            part.replace(dest)
    return dest


def member(root, name):
    p = PurePosixPath(name)
    if (not p.parts or p.is_absolute() or '..' in p.parts or '\\' in name or ':' in name
            or any(PureWindowsPath(part).is_reserved() or part.endswith(('.', ' ')) for part in p.parts)):
        raise ValueError('Unsafe provider archive member: ' + name)
    return root.joinpath(*p.parts)


def unpack(archive, url, root, entry):
    """Expand only within a fresh staging tree. Resolve archive links after all regular writes."""
    links = []
    total = 0
    def write(name, size, mode, source):
        nonlocal total
        total += size
        if total > 6 * 1024**3:
            raise ValueError('Provider archive exceeds expanded size limit')
        path = member(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with source, path.open('xb') as dst:
            shutil.copyfileobj(source, dst)
        path.chmod(0o755 if mode & 0o111 else 0o644)
    if url.endswith(('.zip', '.nupkg')):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                mode = info.external_attr >> 16
                if info.is_dir():
                    member(root, info.filename).mkdir(parents=True, exist_ok=True)
                elif stat.S_ISLNK(mode):
                    links.append((member(root, info.filename), z.read(info).decode(), False))
                else:
                    write(info.filename, info.file_size, mode, z.open(info))
    elif url.endswith(('.tar.xz', '.tar.gz', '.tgz')):
        with tarfile.open(archive, 'r:*') as tar:
            for item in tar:
                if item.isdir() and item.name in ('.','./'):
                    continue
                path = member(root, item.name)
                if item.isdir():
                    path.mkdir(parents=True, exist_ok=True)
                elif item.issym() or item.islnk():
                    links.append((path, item.linkname, item.islnk()))
                elif item.isfile():
                    write(item.name, item.size, item.mode, tar.extractfile(item))
                else:
                    raise ValueError('Unsupported archive member: ' + item.name)
    elif url.endswith('.pkg'):
        subprocess.run(['pkgutil','--expand-full',str(archive),str(root/'package')],check=True,stdout=sys.stderr)
    elif url.endswith('.dmg'):
        with tempfile.TemporaryDirectory() as mount:
            subprocess.run(['hdiutil','attach','-readonly','-nobrowse','-mountpoint',mount,str(archive)],check=True,stdout=sys.stderr)
            try:
                shutil.copytree(Path(mount)/'Blender.app', root/'Blender.app', symlinks=True)
            finally:
                subprocess.run(['hdiutil','detach',mount],check=True,stdout=sys.stderr)
    else:
        shutil.copyfile(archive, root / entry)
    for path, name, hard in links:
        if PureWindowsPath(name).drive or Path(name).is_absolute() or '\\' in name:
            raise ValueError('Absolute archive link')
        source = ((root if hard else path.parent) / name).resolve()
        if not source.is_relative_to(root) or not source.exists() or path.exists():
            raise ValueError('Unresolved or escaping archive link')
        path.parent.mkdir(parents=True, exist_ok=True)
        if hard:
            os.link(source, path)
        else:
            path.symlink_to(os.path.relpath(source, path.parent), target_is_directory=source.is_dir())
    matches = [p for p in root.rglob(entry) if p.is_file() and p.resolve().is_relative_to(root)]
    if len(matches) != 1:
        raise ValueError(f'Expected one {entry} in the upstream distribution, found {len(matches)}')
    matches[0].chmod(matches[0].stat().st_mode | 0o700)
    return matches[0]
