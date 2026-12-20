"""Bounded stdio and process ownership for interactive child commands."""
from contextlib import contextmanager
import os
import queue
import signal
import subprocess
import threading

from .processes import signal_group


def probe_pid(pid):
    """Return for a live PID, raise ProcessLookupError if absent, never signal it on Windows."""
    if os.name != 'nt':
        os.kill(pid, 0)
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE only
    if not handle:
        error = ctypes.get_last_error()
        if error == 87:
            raise ProcessLookupError(pid)
        raise ctypes.WinError(error)
    try:
        status = kernel.WaitForSingleObject(handle, 0)
        if status == 0:
            raise ProcessLookupError(pid)
        if status != 258:  # WAIT_TIMEOUT means the process is still running.
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def start(argv, cwd):
    if os.name == 'nt':
        from .windows_process import OwnedProcess
        return OwnedProcess(argv, cwd, interactive=True)
    return subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)


def signal_owned(process, action):
    try:
        if os.name == 'nt':
            # The private Job owns this process and any descendants. There is no shared console.
            process.terminate()
        else:
            signal_group(process.pid, getattr(signal, action))
    except ProcessLookupError:
        pass


@contextmanager
def capture(process, prompt):
    """Feed stdin while draining both pipes. EOF is a (stream name, None) message."""
    chunks = queue.Queue(maxsize=4)
    stopped = threading.Event()

    def enqueue(name, data):
        while not stopped.is_set():
            try:
                chunks.put((name, data), timeout=0.1)
                return
            except queue.Full:
                pass

    def drain(name, pipe):
        try:
            with pipe:
                while not stopped.is_set():
                    chunk = os.read(pipe.fileno(), 65536)
                    if not chunk:
                        break
                    enqueue(name, chunk)
        except OSError as exc:
            enqueue(name, exc)
        finally:
            enqueue(name, None)

    def feed():
        try:
            with process.stdin as pipe:
                pipe.write(prompt)
        except BrokenPipeError:
            pass

    threads = [threading.Thread(target=drain, args=(name, pipe), daemon=True)
               for name, pipe in [('events', process.stdout), ('stderr', process.stderr)]]
    threads.append(threading.Thread(target=feed, daemon=True))
    for thread in threads:
        thread.start()
    try:
        yield chunks
    finally:
        stopped.set()
        # A descendant may retain a pipe after the original child exits.
        if process.poll() is None or any(thread.is_alive() for thread in threads):
            signal_owned(process, 'SIGKILL')
        for thread in threads:
            thread.join(timeout=2)
