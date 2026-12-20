"""Remote resources of a package: where downloaded files are kept, and the Creator bundles they hold.

A mini game downloads most of its assets after start. Those files can be given beside the package as a WeChat file
cache (``gamecaches/`` with ``cacheList.json``), as any index that maps URLs to files (a JSON list or object of
``url``/``path``), or as a mirror folder of the CDN. The bundle configs found there are counted like the bundles in
the package; the version the package's settings name is the current one, other versions are history. When only another
version was kept, the newest of them stands in.
"""

import json
import re
from collections import Counter
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

MAX_INDEX = 256 * 1024 * 1024
CONFIG = re.compile(r"/([^/]+)/config\.([0-9a-zA-Z]+)\.json$")
MIRROR = "mirror:///"  # the address of a mirrored file whose server is not known


class RemoteFiles:
    """URL -> local file, from every given cache, index or mirror."""

    def __init__(self, paths=()):
        self.files, self.mirrors, self.sources, self.problems = {}, [], [], []
        for path in paths:
            self.add(Path(path).expanduser().resolve())

    def add(self, path):
        if not path.exists():
            self.problems.append(dict(path=str(path), reason="不存在"))
            return
        if path.is_dir() and (path / "cacheList.json").is_file():
            return self._wechat(path)
        index = path if path.is_file() else next((path / name for name in ("CDN-INDEX.json", "RESOURCE-INDEX.json", "url-map.json")
                                                  if (path / name).is_file()), None)
        if index is not None and self._index(index):
            if path.is_dir():
                self.mirrors.append(path)
            return
        if path.is_dir():
            self.mirrors.append(path)
            self.sources.append(dict(path=str(path), kind="mirror", files=None))
            return
        self.problems.append(dict(path=str(path), reason="不是缓存目录、索引文件或镜像目录"))

    def _put(self, url, path, size=None):
        if isinstance(url, str) and url.startswith(("http://", "https://")) and path.is_file():
            self.files.setdefault(url, (path, path.stat().st_size if size is None else size))

    def _wechat(self, root):
        value = json.loads((root / "cacheList.json").read_text(encoding="utf-8"))
        before = len(self.files)
        for url, row in (value.get("files") or {}).items():
            local = str((row or {}).get("url", "")) if isinstance(row, dict) else ""
            relative = local.split("gamecaches/", 1)[1] if "gamecaches/" in local else local.rsplit("/", 1)[-1]
            if relative and ".." not in PurePosixPath(relative).parts:
                self._put(url, root / relative)
        self.sources.append(dict(path=str(root), kind="wechat-cache", files=len(self.files) - before))

    def _index(self, index):
        if index.stat().st_size > MAX_INDEX:
            return False
        try:
            value = json.loads(index.read_text(encoding="utf-8"))
        except (ValueError, UnicodeError):
            return False
        rows = []
        if isinstance(value, dict):
            for key in ("files", "indexedFiles"):
                if isinstance(value.get(key), list):
                    rows += value[key]
                elif isinstance(value.get(key), dict):
                    rows += [dict(url=url, **row) if isinstance(row, dict) else dict(url=url, path=row) for url, row in value[key].items()]
            if not rows and all(isinstance(key, str) and key.startswith("http") for key in value):
                rows = [dict(url=url, path=row) for url, row in value.items()]
        elif isinstance(value, list):
            rows = value
        rows = [row for row in rows if isinstance(row, dict) and isinstance(row.get("path"), str)
                and ".." not in PurePosixPath(row["path"]).parts]
        # The paths of an index are relative to its folder or to one folder below it (a mirror kept beside its index).
        bases = [index.parent, *sorted(path for path in index.parent.iterdir() if path.is_dir())]
        sample = rows[:: max(1, len(rows) // 50)][:50]
        base = max(bases, key=lambda folder: sum((folder / row["path"]).is_file() for row in sample), default=index.parent)
        before = len(self.files)
        for row in rows:
            self._put(row.get("url"), base / row["path"], row.get("bytes") if isinstance(row.get("bytes"), int) else None)
        if len(self.files) == before:
            return False
        self.sources.append(dict(path=str(index), kind="index", files=len(self.files) - before))
        return True

    def find(self, url):
        """The local file of one URL, or None."""
        if url in self.files:
            return self.files[url][0]
        parts = [part for part in urlsplit(url).path.split("/") if part]
        for root in self.mirrors:
            for start in range(len(parts)):
                candidate = root.joinpath(*parts[start:])
                if candidate.is_file():
                    return candidate
        return None

    def under(self, prefix):
        """(url, path, bytes) of the files whose URL starts with prefix, a folder."""
        rows = {url: (url, path, size) for url, (path, size) in self.files.items() if url.startswith(prefix)}
        parts = [part for part in urlsplit(prefix).path.split("/") if part]
        for root in self.mirrors:
            folder = next((root.joinpath(*parts[start:]) for start in range(len(parts))
                           if root.joinpath(*parts[start:]).is_dir()), None)
            for path in sorted(folder.rglob("*")) if folder else ():
                if path.is_file() and not path.is_symlink():
                    url = prefix.rstrip("/") + "/" + path.relative_to(folder).as_posix()
                    rows.setdefault(url, (url, path, path.stat().st_size))
        return list(rows.values())

    def mirrored_bundles(self):
        """{bundle name: (address, path)} of the newest bundle config in every bundle folder of the mirrors."""
        found = {}
        for root in self.mirrors:
            for path in root.rglob("config.*.json"):
                url = MIRROR + path.relative_to(root).as_posix()
                match = CONFIG.search(url)
                if match and (match[1] not in found or path.stat().st_mtime > found[match[1]][1].stat().st_mtime):
                    found[match[1]] = (url, path)
        return found


def bundle_server(remote, bundles):
    """The server address under which files of these bundles were downloaded, for a game that sets it at run time."""
    counted = Counter(url[:at] for url in remote.files if (match := CONFIG.search(url)) and match[1] in bundles
                      and (at := url.find(f"/remote/{match[1]}/config.")) > 0)
    return counted.most_common(1)[0][0] if counted else None


def bundle_configs(remote, server, bundles, versions):
    """Current and historical configs of the remote bundles:
    {name: dict(current=(url, path)|None, other=whether that is not the version the package names, history=[url])}."""
    result = {}
    for name in bundles:
        version = (versions or {}).get(name)
        url = f"{server.rstrip('/')}/remote/{name}/config.{version}.json" if server and version else None
        current = (url, remote.find(url)) if url and remote.find(url) else None
        if current is None and server and not version:
            # Without a declared version the only config under the current server address is taken.
            found = [(u, p) for u, (p, _) in remote.files.items() if u.startswith(server.rstrip("/") + f"/remote/{name}/config.")]
            current = found[0] if len(found) == 1 else None
        history = sorted(u for u in remote.files if CONFIG.search(u) and CONFIG.search(u)[1] == name and (not current or u != current[0]))
        other = current is None and bool(history)
        if other:
            newest = max(history, key=lambda item: remote.files[item][0].stat().st_mtime)
            current = (newest, remote.files[newest][0])
            history.remove(newest)
        result[name] = dict(current=current, other=other, history=history, url=url)
    return result
