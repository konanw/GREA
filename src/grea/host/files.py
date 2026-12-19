"""Local-filesystem locks, atomic publication and cleanup."""
import contextlib
import ctypes
import os
import shutil
import stat
import sys
import tempfile
import time

from grea.host.paths import Path


def is_link(path):
    path=Path(path)
    return path.is_symlink() or bool(getattr(path.lstat(),'st_file_attributes',0)&0x400) if path.exists() else path.is_symlink()


def lock_descriptor(fd, *, write=True, blocking=True):
    """Acquire a whole-file transaction lock until this descriptor is closed."""
    if os.name == 'nt':
        from ctypes import wintypes as w
        import msvcrt
        class Overlapped(ctypes.Structure):
            _fields_ = [('Internal',ctypes.c_size_t),('InternalHigh',ctypes.c_size_t),
                        ('Offset',w.DWORD),('OffsetHigh',w.DWORD),('hEvent',w.HANDLE)]
        api = ctypes.WinDLL('kernel32', use_last_error=True)
        api.LockFileEx.argtypes = [w.HANDLE,w.DWORD,w.DWORD,w.DWORD,w.DWORD,ctypes.POINTER(Overlapped)]
        api.LockFileEx.restype = w.BOOL
        api.UnlockFileEx.argtypes = [w.HANDLE,w.DWORD,w.DWORD,w.DWORD,ctypes.POINTER(Overlapped)]
        api.UnlockFileEx.restype = w.BOOL
        handle = msvcrt.get_osfhandle(fd); state = Overlapped()
        # Synchronous handle, offset zero, one byte (including an empty file).
        if not api.LockFileEx(handle, (2 if write else 0) | (0 if blocking else 1), 0, 1, 0, ctypes.byref(state)):
            error=ctypes.get_last_error()
            if error==33 and not blocking:raise BlockingIOError(error,'Lock already held')
            raise ctypes.WinError(error)
    else:
        import fcntl
        fcntl.flock(fd, (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | (0 if blocking else fcntl.LOCK_NB))


@contextlib.contextmanager
def file_lock(path, *, write=True, blocking=True):
    with Path(path).open('rb') as stream:
        lock_descriptor(stream.fileno(), write=write, blocking=blocking)
        yield


@contextlib.contextmanager
def staged_file(path, content, *, durable=False):
    """Yield a closed, same-directory temporary file for atomic publication."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
        yield temporary
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def atomic_write(path, content, *, durable=False):
    """Atomically write bytes, allowing brief Windows sharing conflicts to clear."""
    with staged_file(path, content, durable=durable) as temporary:
        if os.name == 'nt':
            for delay in (0.05, 0.1, 0.2):
                try:
                    os.replace(temporary, path)
                    return
                except PermissionError as error:
                    # 32: another process holds the new file, 5: somebody is reading the file being replaced.
                    if getattr(error, 'winerror', None) not in (5, 32):
                        raise
                    time.sleep(delay)
        os.replace(temporary, path)


def remove_tree(path, *, ignore_errors=False):
    """Remove an owned tree, including read-only files such as Git objects."""
    if os.name != 'nt':
        shutil.rmtree(path, ignore_errors=ignore_errors)
        return

    def retry_readonly(operation, name, error):
        try:
            if operation not in (os.unlink, os.rmdir) or getattr(error, 'winerror', None) != 5:
                raise error
            attributes = os.lstat(name).st_file_attributes
            if not attributes & stat.FILE_ATTRIBUTE_READONLY or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise error
            os.chmod(name, stat.S_IWRITE)
            operation(name)
        except OSError:
            if not ignore_errors:
                raise

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry_readonly)
    else:
        shutil.rmtree(path, onerror=lambda operation, name, exc_info: retry_readonly(operation, name, exc_info[1]))


def publish_directory(source, target):
    from ..common import GreaError
    source, target = Path(source).absolute(), Path(target).absolute()
    if os.name == 'nt':
        from ctypes import wintypes as w
        api = ctypes.WinDLL('kernel32', use_last_error=True)
        api.MoveFileExW.argtypes = [w.LPCWSTR,w.LPCWSTR,w.DWORD]
        api.MoveFileExW.restype = w.BOOL
        def extended(path):
            value = str(path)
            if value.startswith('\\\\?\\GLOBALROOT\\Device\\HarddiskVolume'):
                # A normalized local volume path from the lowbox-safe resolver.
                import re
                if not re.match(r'^\\\\\?\\GLOBALROOT\\Device\\HarddiskVolume[0-9]+\\',value):
                    raise GreaError('UNSUPPORTED_FILESYSTEM','Publication requires a local volume.')
                return value
            if value.startswith('\\\\'):raise GreaError('UNSUPPORTED_FILESYSTEM','Publication requires a local volume.')
            return '\\\\?\\'+value
        # No REPLACE_EXISTING and no COPY_ALLOWED: never copy/delete across volumes.
        if not api.MoveFileExW(extended(source), extended(target), 0):
            raise GreaError('PUBLICATION_FAILED','Atomic publication refused; staged project retained.',
                            details={'winerror':ctypes.get_last_error()})
        return
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin':
        call = library.renamex_np
        call.argtypes = [ctypes.c_char_p,ctypes.c_char_p,ctypes.c_uint]
        args = (os.fsencode(source),os.fsencode(target),4)
    elif sys.platform.startswith('linux') and hasattr(library,'renameat2'):
        call = library.renameat2
        call.argtypes = [ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
        args = (-100,os.fsencode(source),-100,os.fsencode(target),1)
    else: raise GreaError('UNSUPPORTED_PLATFORM','Atomic no-replace directory publication is unavailable.')
    call.restype = ctypes.c_int
    if call(*args):
        raise GreaError('PUBLICATION_FAILED','Atomic publication refused; staged project retained.',
                        details={'errno':ctypes.get_errno()})


def private_directory(parent=None,prefix='grea-'):
    """Owner-private staging; include the current lowbox SID only when needed."""
    import re
    from .paths import in_appcontainer
    if not re.fullmatch(r'[A-Za-z0-9._-]{1,64}',prefix):raise ValueError('Invalid staging prefix')
    if in_appcontainer():
        from .windows_security import private_directory as create
        return create(Path(parent or tempfile.gettempdir()).resolve(strict=True),prefix)
    return Path(tempfile.mkdtemp(prefix=prefix,dir=parent))


@contextlib.contextmanager
def temporary_directory(prefix='grea-',dir=None):
    path=private_directory(dir,prefix)
    try:yield str(path)
    finally:shutil.rmtree(path)
