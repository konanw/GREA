"""Read the members of an original package where they are: APK, XAPK with its split APKs, plain wxapkg or a folder.

Nothing is unpacked into the output. A member is read on demand and only up to a limit, so a large package costs
little more than its index. Encrypted, linked or special entries are listed and never followed.
"""

import contextlib
import hashlib
import io
import os
import shutil
import stat
import struct
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MAX_MEMBERS = 500_000
MAX_NESTED = 128
NESTED_BYTES = 16 * 1024 ** 3


class Blocked(Exception):
    """The package must be prepared before it can be analysed. ``command`` is the GREA command that does it."""

    def __init__(self, code, message, command=None):
        super().__init__(message)
        self.code, self.message, self.command = code, message, command


@dataclass
class Member:
    path: str          # path inside its container, with "/" separators
    size: int
    container: str     # "" for the package itself, else the nested APK's path
    reader: object     # callable(limit) -> bytes
    opener: object = None  # callable() -> seekable binary stream
    superseded: bool = False  # an older or second copy of a file that was already read

    @property
    def location(self):
        return f"{self.container}!{self.path}" if self.container else self.path

    @property
    def name(self):
        return PurePosixPath(self.path).name

    def read(self, limit=None):
        return self.reader(limit)

    @contextlib.contextmanager
    def open(self):
        """A seekable stream of the member, for formats that are read at offsets."""
        if self.opener is None:
            yield io.BytesIO(self.read())
            return
        with self.opener() as stream:
            yield stream


class _Slice(io.RawIOBase):
    """One member of a wxapkg as a seekable stream."""

    def __init__(self, path, offset, size):
        self.stream, self.offset, self.size, self.position = path.open("rb"), offset, size, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, position, whence=0):
        self.position = {0: position, 1: self.position + position, 2: self.size + position}[whence]
        return self.position

    def tell(self):
        return self.position

    def readinto(self, buffer):
        count = max(0, min(len(buffer), self.size - self.position))
        self.stream.seek(self.offset + self.position)
        data = self.stream.read(count)
        buffer[:len(data)] = data
        self.position += len(data)
        return len(data)

    def close(self):
        self.stream.close()
        super().close()


def _safe(name):
    parts = PurePosixPath(name.replace("\\", "/").lstrip("/")).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        return None
    return "/".join(parts)


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def kind_of_source(source):
    source = Path(source)
    if source.is_dir():
        return "directory"
    with source.open("rb") as stream:
        head = stream.read(32)
    if head.startswith(b"V1MMWX"):
        raise Blocked("SOURCE_ENCRYPTED", "这是微信加密包。确认有权处理后，先用它的 AppID 解密，再分析解密后的包。",
                      ["grea", "source", "decrypt-v1mmwx-wxapkg", "APPID", str(source),
                       str(source.with_name(source.stem + "-plain.wxapkg"))])
    if head.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(source) as archive:
            names = archive.namelist()
        if "AndroidManifest.xml" in names:
            return "apk"
        if any(name.lower().endswith(".apk") for name in names):
            return "xapk"
        raise Blocked("SOURCE_UNKNOWN", "这是 ZIP 文件，但里面既没有 AndroidManifest.xml，也没有 APK。")
    if len(head) >= 14 and head[0] == 0xBE and head[13] == 0xED:
        return "wxapkg"
    raise Blocked("SOURCE_UNKNOWN", "无法识别这个文件。支持 APK、XAPK、普通 wxapkg 和解包后的目录。",
                  ["grea", "analyze", "inspect-target", "--path", str(source)])


def _zip_members(archive, container, skipped):
    rows = []
    for item in archive.infolist():
        if item.is_dir():
            continue
        name = _safe(item.filename)
        kind = stat.S_IFMT(item.external_attr >> 16)
        if name is None or kind not in (0, stat.S_IFREG):
            skipped.append(f"{container}!{item.filename}" if container else item.filename)
            continue
        if item.flag_bits & 1:
            skipped.append((f"{container}!{name}" if container else name) + "（加密条目）")
            continue

        def reader(limit, item=item):
            with archive.open(item) as stream:
                return stream.read(item.file_size if limit is None else min(limit, item.file_size))
        rows.append(Member(name, item.file_size, container, reader, lambda item=item: archive.open(item)))
    return rows


def _wxapkg_members(path, skipped, container=""):
    with path.open("rb") as stream:
        header = stream.read(18)
        _, index_size, _ = struct.unpack_from(">III", header, 1)
        count = struct.unpack_from(">I", header, 14)[0]
        index = stream.read(max(0, index_size - 4))
    total, rows, at = path.stat().st_size, [], 0
    for _ in range(min(count, MAX_MEMBERS)):
        if at + 4 > len(index):
            break
        length = struct.unpack_from(">I", index, at)[0]
        raw = index[at + 4:at + 4 + length]
        at += 4 + length
        if at + 8 > len(index):
            break
        offset, size = struct.unpack_from(">II", index, at)
        at += 8
        name = _safe(raw.decode("utf-8", errors="replace"))
        if name is None or offset + size > total:
            skipped.append(raw.decode("utf-8", errors="replace"))
            continue

        def reader(limit, offset=offset, size=size):
            with path.open("rb") as stream:
                stream.seek(offset)
                return stream.read(size if limit is None else min(limit, size))
        rows.append(Member(name, size, container, reader, lambda offset=offset, size=size: _Slice(path, offset, size)))
    return rows


def _directory_members(root, skipped):
    rows = []
    for folder, directories, files in os.walk(root):
        directories.sort()
        for name in sorted(files):
            path = Path(folder) / name
            relative = path.relative_to(root).as_posix()
            if path.is_symlink() or not path.is_file():
                skipped.append(relative)
                continue

            def reader(limit, path=path):
                with path.open("rb") as stream:
                    return stream.read() if limit is None else stream.read(limit)
            rows.append(Member(relative, path.stat().st_size, "", reader, lambda path=path: path.open("rb")))
            if len(rows) > MAX_MEMBERS:
                return rows
        for name in list(directories):
            if (Path(folder) / name).is_symlink():
                directories.remove(name)
                skipped.append((Path(folder) / name).relative_to(root).as_posix())
    return rows


class Package:
    """The members of one source. Use as a context manager; nested APKs live in temporary files until it closes."""

    def __init__(self, source):
        self.source = Path(source)
        self.kind = kind_of_source(self.source)
        self.stack = contextlib.ExitStack()
        self.skipped, self.members, self.apks, self.handles = [], [], [], {}
        # Packages inside a folder that are encrypted (V1MMWX); they are listed, never read.
        self.encrypted, self.packages = [], []

    def __enter__(self):
        if self.kind == "directory":
            self.members = _directory_members(self.source, self.skipped)
            self.expand_packages()
        elif self.kind == "wxapkg":
            self.members = _wxapkg_members(self.source, self.skipped)
        else:
            outer = self.stack.enter_context(zipfile.ZipFile(self.source))
            self.members = _zip_members(outer, "", self.skipped)
            if self.kind == "apk":
                self.apks = [""]
            else:
                total = 0
                for member in [m for m in self.members if m.path.lower().endswith(".apk")][:MAX_NESTED]:
                    total += member.size
                    if total > NESTED_BYTES:
                        self.skipped.append(member.path + "（超出嵌套包总量）")
                        continue
                    handle = self.stack.enter_context(tempfile.TemporaryFile())
                    with outer.open(member.path) as stream:
                        shutil.copyfileobj(stream, handle, 1024 * 1024)
                    try:
                        nested = self.stack.enter_context(zipfile.ZipFile(handle))
                    except zipfile.BadZipFile:
                        self.skipped.append(member.path + "（不是有效的 APK）")
                        continue
                    self.members.extend(_zip_members(nested, member.path, self.skipped))
                    self.apks.append(member.path)
                    self.handles[member.path] = handle
        return self

    def expand_packages(self):
        """A folder of mini-game packages (main package and subpackages) is read like one package."""
        for member in [m for m in self.members if m.path.lower().endswith(".wxapkg")][:MAX_NESTED]:
            head = member.read(16)
            path = self.source / member.path
            if head.startswith(b"V1MMWX"):
                self.encrypted.append(member.path)
            elif len(head) >= 14 and head[0] == 0xBE and head[13] == 0xED:
                self.members.extend(_wxapkg_members(path, self.skipped, member.path))
                self.packages.append(member.path)

    def __exit__(self, *exc):
        self.stack.close()

    def find(self, path, container=None):
        for member in self.members:
            if member.path == path and (container is None or member.container == container):
                return member
        return None

    @contextlib.contextmanager
    def apk_stream(self, container):
        """A seekable stream of one APK, for its signing block: the package itself for a plain APK."""
        if container == "" and self.kind == "apk":
            with self.source.open("rb") as stream:
                yield stream
            return
        handle = self.handles.get(container)
        if handle is None:
            yield None
            return
        handle.seek(0)
        yield handle
