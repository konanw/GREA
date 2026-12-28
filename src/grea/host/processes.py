"""Background processes: start one that outlives its caller, recognise it later, and stop only what belongs to it.

A process id alone proves nothing, because the system gives it to another program after the process ends. Every
decision about a process that is not our own child therefore compares the start time recorded when it was running.
"""
import os
import signal
import subprocess
import sys
import time

ALIVE = 258  # WAIT_TIMEOUT: the process object is not signalled yet.


def started(pid):
    """The system's start time of a live process as text; None when it has ended or is not ours to inspect."""
    if type(pid) is not int or pid <= 0:
        return None
    if os.name == 'nt':
        handle = _open(pid, 0x1000 | 0x100000)  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        if not handle:
            return None
        try:
            return _created(handle)
        finally:
            _kernel().CloseHandle(handle)
    if sys.platform == 'darwin':
        row = _darwin(pid)
        return None if row is None or row[0] == 5 else row[2]  # 5: ended, not collected by its parent yet
    row = _linux(pid)
    return None if row is None or row[0] in 'ZX' else row[2]


def same(pid, identity):
    return identity is not None and started(pid) == identity


def usage(pid):
    """Processor seconds and memory in bytes of a live process, or None when it has ended or is not ours to inspect."""
    if os.name == 'nt':
        return _windows_usage(pid)
    if sys.platform != 'darwin':
        return _linux_usage(pid)
    try:
        done = subprocess.run(['ps', '-o', 'time=,rss=', '-p', str(pid)], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    parts = done.stdout.split()
    return (_clock(parts[0]), int(parts[1]) * 1024) if len(parts) == 2 else None


def _clock(text):
    """Seconds of a processor time as ps prints it: [[days-]hours:]minutes:seconds."""
    days, _, rest = text.rpartition('-')
    seconds = 0.0
    for part in rest.split(':'):
        seconds = seconds * 60 + float(part)
    return seconds + 86400 * int(days or 0)


def _members(pgid):
    """Process ids of a POSIX process group, with those that have ended and wait to be collected."""
    if sys.platform == 'darwin':
        import ctypes
        library = ctypes.CDLL('/usr/lib/libproc.dylib')
        rows = (ctypes.c_int * 4096)()
        count = library.proc_listpgrppids(int(pgid), rows, ctypes.sizeof(rows))
        return [pid for pid in rows[:max(0, min(count, len(rows)))] if pid > 0]
    return [int(name) for name in os.listdir('/proc') if name.isdigit() and (_linux(int(name)) or (0, 0))[1] == pgid]


def group(pgid):
    """Live processes of a POSIX process group."""
    return [pid for pid in _members(pgid) if started(pid) is not None]


def _running(pid):
    """Whether a process may still run; True for another user's, about which the system tells nothing."""
    from .interactive import probe_pid

    if started(pid) is not None:
        return True
    try:
        probe_pid(pid)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return False


def signal_group(pgid, number):
    """Signal a POSIX process group of our own. Returns False when nothing in it is left to signal.

    macOS refuses with EPERM, not ESRCH, when all members have ended and wait to be collected. The refusal is raised
    only when a member still runs, after a moment for one that is just ending.
    """
    deadline = time.monotonic() + 0.5
    while True:
        try:
            os.killpg(pgid, number)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            if not any(_running(pid) for pid in _members(pgid)):
                return False
            if time.monotonic() >= deadline:
                raise
        time.sleep(0.02)


def command_line(pid):
    """The arguments of one of our processes, or '' when the system does not tell."""
    try:
        return subprocess.run(['ps', '-ww', '-p', str(pid), '-o', 'command='], capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=10, stdin=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ''


def stop(pid, identity, number=signal.SIGTERM):
    """Signal one recorded process; on Windows end it. Returns False when that process no longer exists."""
    if os.name != 'nt':
        if not same(pid, identity):
            return False
        try:
            os.kill(pid, number)
        except ProcessLookupError:
            return False
        return True
    handle = _open(pid, 0x1000 | 0x100000 | 1)  # also PROCESS_TERMINATE
    if not handle:
        return False
    try:  # The open handle keeps the id from being reused between the comparison and the end.
        return _created(handle) == identity and bool(_kernel().TerminateProcess(handle, 1))
    finally:
        _kernel().CloseHandle(handle)


def direct_interpreter(argv, environment):
    """Start Python itself instead of the launcher of a Windows virtual environment.

    That launcher is a second process with a job of its own, which a new background process could not leave. The
    variable is how the launcher, and multiprocessing, tell Python which environment it belongs to.
    """
    base = getattr(sys, '_base_executable', sys.executable)
    if os.name != 'nt' or argv[0] != sys.executable or base == sys.executable:
        return argv, environment
    return [base, *argv[1:]], dict(environment, __PYVENV_LAUNCHER__=sys.executable)


def spawn_background(argv, cwd, environment, log):
    """Start a process that no longer depends on its caller, terminal or MCP server. ``log`` takes all its output."""
    argv, environment = direct_interpreter(argv, environment)
    options = dict(cwd=cwd, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    if os.name != 'nt':
        return subprocess.Popen(argv, start_new_session=True, **options)
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(argv, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
    except PermissionError:
        # The caller's job keeps its processes. It may still let this one live on, which independent() tells.
        return subprocess.Popen(argv, creationflags=flags, **options)


def independent():
    """Whether this process survives the program that started it; False when a Windows job may still end it."""
    if os.name != 'nt':
        return os.getsid(0) == os.getpid()
    import ctypes
    from ctypes import wintypes
    kernel = _kernel()
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    inside = wintypes.BOOL(True)
    return bool(kernel.IsProcessInJob(kernel.GetCurrentProcess(), None, ctypes.byref(inside))) and not inside.value


class Child:
    """One command with its output in two files. On Windows a private job holds it and everything it starts."""

    def __init__(self, argv, cwd, environment, out, err, inherit=()):
        self.pumps = []
        if os.name != 'nt':
            self.process = subprocess.Popen(argv, cwd=cwd, env=environment, stdin=subprocess.DEVNULL, stdout=out,
                                            stderr=err, pass_fds=tuple(inherit))
            return
        import shutil
        import threading

        from .windows_process import OwnedProcess
        self.process = OwnedProcess(argv, cwd, env=environment)
        for pipe, target in ((self.process.stdout, out), (self.process.stderr, err)):
            pump = threading.Thread(target=shutil.copyfileobj, args=(pipe, target), daemon=True)
            pump.start()
            self.pumps.append(pump)

    @property
    def pid(self):
        return self.process.pid

    def wait(self, seconds):
        """The exit code, or None while the command is still running."""
        try:
            return self.process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            return None

    def interrupt(self, grace, signalled=False):
        """Let the command end its own programs first; after the grace period end it.

        ``signalled``: the terminal has already sent the interrupt to the command as well.
        """
        try:
            if os.name != 'nt':
                if not signalled and self.process.poll() is None:
                    self.process.send_signal(signal.SIGINT)
                if self.wait(grace) is None:
                    self.process.terminate()
                    self.wait(10)
        except KeyboardInterrupt:  # Asked again: stop waiting.
            pass
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=10)

    def close(self):
        """Collect the output. On Windows this also ends programs the command left behind."""
        if os.name != 'nt':
            return
        self.process.settle()
        for pump in self.pumps:
            pump.join(timeout=10)
        self.process.stdout.close()
        self.process.stderr.close()
        self.process.close()


def end_all(members, grace=10):
    """End recorded (pid, start time) pairs, forcibly after the grace period. Returns those that are still there."""
    for number, seconds in ((signal.SIGTERM, grace), (getattr(signal, 'SIGKILL', signal.SIGTERM), 5)):
        members = [row for row in members if stop(*row, number)]
        deadline = time.monotonic() + seconds
        while members and time.monotonic() < deadline:
            time.sleep(0.1)
            members = [row for row in members if same(*row)]
        if not members:
            break
    return members


# -- system calls ------------------------------------------------------------------------------------------------


def _darwin(pid):
    """(state, process group, start time) from proc_bsdinfo; ``ps`` is not available inside some sandboxes."""
    import ctypes
    import struct
    buffer = ctypes.create_string_buffer(136)
    library = ctypes.CDLL('/usr/lib/libproc.dylib')
    library.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    if library.proc_pidinfo(pid, 3, 0, buffer, len(buffer)) != len(buffer):
        return None
    seconds, micros = struct.unpack_from('QQ', buffer, 120)
    return struct.unpack_from('I', buffer, 4)[0], struct.unpack_from('I', buffer, 100)[0], f'{seconds}.{micros:06d}'


def _linux_fields(pid):
    """The fields of /proc/<pid>/stat after the program's name, which may hold spaces: the state is the first."""
    with open(f'/proc/{pid}/stat', encoding='utf-8', errors='replace') as stream:
        return stream.read().rpartition(')')[2].split()


def _linux_usage(pid):
    """ps would give whole seconds only."""
    try:
        fields = _linux_fields(pid)
    except OSError:
        return None
    if fields[0] in 'ZX':
        return None
    return (int(fields[11]) + int(fields[12])) / os.sysconf('SC_CLK_TCK'), int(fields[21]) * os.sysconf('SC_PAGE_SIZE')


def _linux(pid):
    """(state, process group, start time) from /proc; the boot id separates equal tick counts of two boots."""
    try:
        fields = _linux_fields(pid)
        with open('/proc/sys/kernel/random/boot_id', encoding='ascii') as stream:
            boot = stream.read().strip()
    except OSError:
        return None
    return fields[0], int(fields[2]), boot + ':' + fields[19]


def _kernel():
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4]
    return kernel


def _open(pid, access):
    return _kernel().OpenProcess(access, False, pid)


def _times(handle):
    """Creation, end, kernel and user time of a process that still runs, in units of 100 nanoseconds; None when it has ended."""
    import ctypes
    from ctypes import wintypes
    kernel = _kernel()
    if kernel.WaitForSingleObject(handle, 0) != ALIVE:
        return None
    times = [wintypes.FILETIME() for _ in range(4)]
    if not kernel.GetProcessTimes(handle, *map(ctypes.byref, times)):
        return None
    return [time.dwHighDateTime << 32 | time.dwLowDateTime for time in times]


def _created(handle):
    times = _times(handle)
    return times and str(times[0])


def _windows_usage(pid):
    import ctypes
    from ctypes import wintypes

    class Memory(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
        _fields_ = [('size', wintypes.DWORD), ('faults', wintypes.DWORD), ('peak', ctypes.c_size_t), ('used', ctypes.c_size_t),
                    *[(f'other{number}', ctypes.c_size_t) for number in range(6)]]

    kernel = _kernel()
    kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Memory), wintypes.DWORD]
    handle = _open(pid, 0x1000 | 0x100000 | 0x10)  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE | VM_READ
    if not handle:
        return None
    try:
        times, memory = _times(handle), Memory(size=ctypes.sizeof(Memory))
        if not times or not kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.size):
            return None
        return (times[2] + times[3]) / 1e7, memory.used
    finally:
        kernel.CloseHandle(handle)
