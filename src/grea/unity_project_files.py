"""Contained, bounded file access for Unity project inspection and generation.

Shared by unity_projects (read-only inspection) and unity_generation (create-only recipe),
so neither imports the other's internals.
"""
import hashlib
import json
import os
from pathlib import PurePosixPath
from grea.host.paths import Path
import re
import stat

from .common import GreaError

KEYWORDS = set('abstract as base bool break byte case catch char checked class const continue decimal default delegate do double else enum event explicit extern false finally fixed float for foreach goto if implicit in int interface internal is lock long namespace new null object operator out override params private protected public readonly ref return sbyte sealed short sizeof stackalloc static string struct switch this throw true try typeof uint ulong unchecked unsafe ushort using virtual void volatile while'.split())
RESERVED = {'con', 'prn', 'aux', 'nul', *('com'+str(n) for n in range(1, 10)), *('lpt'+str(n) for n in range(1, 10))}


def relative(value, allow_dot=False):
    if allow_dot and value == '.':
        return value
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise GreaError('INVALID_PROJECT_PATH', 'Expected a bounded relative path.')
    parts = value.split('/')
    if any(p in ('', '.', '..') or p[-1:] in (' ', '.') or re.search(r'[\\<>:"|?*\x00-\x1f]', p)
           or p.split('.')[0].casefold() in RESERVED for p in parts):
        raise GreaError('INVALID_PROJECT_PATH', 'Path must be relative, portable and contain no traversal or reserved component.', details={'path': value})
    return value


def overlaps(a, b):
    a, b = PurePosixPath(a), PurePosixPath(b)
    return a == b or a in b.parents or b in a.parents


def strict_json(data, name):
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                raise ValueError('Duplicate JSON member')
            out[key] = value
        return out
    try:
        return json.loads(data, object_pairs_hook=pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Non-JSON constant')))
    except (ValueError, UnicodeError, RecursionError) as error:
        raise GreaError('INVALID_PROJECT_JSON', 'Expected strict UTF-8 JSON without duplicate keys.', details={'path': name}) from error


class Reader:
    """Never traverses symlinks, follows special files, or imports project code."""
    def __init__(self, root, max_files, max_bytes, cancel):
        supplied = Path(root).expanduser().absolute()
        if supplied.is_symlink() or (supplied.exists() and getattr(supplied.lstat(),'st_file_attributes',0)&0x400) or not supplied.is_dir():
            raise GreaError('INVALID_PROJECT_ROOT', 'Project root must be an existing non-symlink directory.')
        self.root = supplied.resolve()
        self.root_identity = (self.root.stat().st_dev, self.root.stat().st_ino)
        self.max_files, self.max_bytes, self.cancel = max_files, max_bytes, cancel
        self.data, self.identities, self.tokens, self.directories = {}, {}, {}, {}
        self.bytes = 0
        self.missing = set()

    def check_cancel(self):
        if self.cancel is not None and self.cancel.is_set():
            raise GreaError('CANCELLED', 'Read-only project inspection cancelled.')

    def path(self, rel):
        relative(rel, allow_dot=True)
        path = self.root
        for part in PurePosixPath(rel).parts:
            path /= part
            if path.is_symlink() or (path.exists() and getattr(path.lstat(),'st_file_attributes',0)&0x400):
                raise GreaError('UNSAFE_PROJECT_ENTRY', 'Symlink paths are not inspected.', details={'path': rel})
            if path.exists() and path != self.root / rel and not path.is_dir():
                raise GreaError('PATH_CONFLICT', 'A parent component is not a directory.', details={'path': rel})
        if not path.resolve().is_relative_to(self.root):
            raise GreaError('UNSAFE_PROJECT_ENTRY', 'Path escapes project root.')
        if not path.exists():
            self.missing.add(rel)
        return path

    def open_fd(self, rel, directory=False):
        """On POSIX anchor each component to an fd: an ancestor-symlink race cannot escape."""
        if os.open in os.supports_dir_fd and hasattr(os, 'O_NOFOLLOW'):
            flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0)
            descriptor = os.open(self.root, flags | os.O_DIRECTORY)
            try:
                current = os.fstat(descriptor)
                if (current.st_dev, current.st_ino) != self.root_identity:
                    raise GreaError('STALE_INPUT', 'Project root was replaced during inspection.')
                parts = PurePosixPath(rel).parts
                for index, part in enumerate(parts):
                    next_fd = os.open(part, flags | (os.O_DIRECTORY if directory or index < len(parts)-1 else 0), dir_fd=descriptor)
                    os.close(descriptor)
                    descriptor = next_fd
                result = descriptor
                descriptor = None
                return result
            finally:
                if descriptor is not None:
                    os.close(descriptor)
        if os.name=='nt':
            from .host.windows_files import open_fd
            return open_fd(self.path(rel))
        return os.open(self.path(rel), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))

    @staticmethod
    def token(s):
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode)

    def read(self, rel, json_file=False):
        self.check_cancel()
        path = self.path(rel)
        if rel in self.data:
            if json_file and len(self.data[rel]) > 1048576:
                raise GreaError('RESOURCE_LIMIT', 'JSON input exceeds the parsing budget.', details={'path': rel})
            return self.data[rel]
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise GreaError('UNSAFE_PROJECT_ENTRY', 'Only regular files can be inspected.', details={'path': rel})
        if len(self.identities) >= self.max_files or self.bytes + before.st_size > self.max_bytes or (json_file and before.st_size > 1048576):
            raise GreaError('RESOURCE_LIMIT', 'Inspection budget exceeded; no complete plan was produced.', details={'path': rel})
        if os.name=='nt':
            from .host.windows_files import path_token,fd_token
            original=path_token(path)
        with os.fdopen(self.open_fd(rel), 'rb') as handle:
            if (fd_token(handle.fileno()) != original) if os.name=='nt' else (self.token(os.fstat(handle.fileno())) != self.token(before)):
                raise GreaError('STALE_INPUT', 'File changed before it could be inspected.', details={'path': rel})
            data = handle.read(min(before.st_size + 1, self.max_bytes - self.bytes + 1))
            after = os.fstat(handle.fileno())
            if os.name=='nt':opened=fd_token(handle.fileno())
        changed=(original!=opened or path_token(path)!=original) if os.name=='nt' else (self.token(before)!=self.token(after) or self.token(path.lstat())!=self.token(before))
        if changed or len(data)!=before.st_size:
            raise GreaError('STALE_INPUT', 'File changed during inspection.', details={'path': rel})
        self.path(rel)
        self.bytes += len(data)
        self.tokens[rel] = opened if os.name=='nt' else self.token(after)
        self.data[rel] = data
        guid = re.search(rb'^guid: ([0-9a-f]{32})\s*$', data, re.M) if rel.endswith('.meta') else None
        self.identities[rel] = {'path': rel, 'kind': 'file', 'bytes': len(data),
                                'sha256': hashlib.sha256(data).hexdigest(), 'guid': guid[1].decode() if guid else None}
        return data

    def children(self, rel):
        self.check_cancel()
        path = self.path(rel)
        if not path.is_dir():
            raise GreaError('PATH_CONFLICT', 'Expected a directory.', details={'path': rel})
        names = []
        descriptor = self.open_fd(rel, directory=True) if os.scandir in os.supports_fd else None
        try:
            with os.scandir(descriptor if descriptor is not None else path) as entries:
                for entry in entries:
                    names.append(entry.name)
                    if len(names) > self.max_files:
                        raise GreaError('RESOURCE_LIMIT', 'Directory entry budget exceeded.')
        finally:
            if descriptor is not None:
                os.close(descriptor)
        names.sort()
        self.directories[rel] = names
        return names

    def scan(self, rel):
        path = self.path(rel)
        if not path.exists():
            return
        if not path.is_dir():
            self.read(rel)
            return
        pending = [rel]
        while pending:
            current = pending.pop()
            names = self.children(current)
            if len(self.identities) >= self.max_files:
                raise GreaError('RESOURCE_LIMIT', 'Inventory entry budget exceeded.')
            self.identities[current] = {'path': current, 'kind': 'directory', 'bytes': 0, 'sha256': None, 'guid': None}
            for name in names:
                relative(name)
                child = str(PurePosixPath(current) / name)
                p = self.path(child)
                if p.is_dir():
                    pending.append(child)
                else:
                    self.read(child)

    def recheck(self):
        for rel in sorted(self.missing):
            if self.path(rel).exists():
                raise GreaError('STALE_INPUT', 'Previously absent input appeared during inspection.', details={'path': rel})
        for rel, token in self.tokens.items():
            self.check_cancel()
            if os.name=='nt':
                from .host.windows_files import path_token
                current=path_token(self.path(rel))
            else:current=self.token(self.path(rel).lstat())
            if current != token:
                raise GreaError('STALE_INPUT', 'Input changed before report completion.', details={'path': rel})
        for rel, names in list(self.directories.items()):
            if self.children(rel) != names:
                raise GreaError('STALE_INPUT', 'Directory membership changed during inspection.', details={'path': rel})
