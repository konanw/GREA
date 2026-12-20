"""Stopping an owned process group: ended, uncollected members are no error; a program out of reach still is."""

import os
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from grea import runner
from grea.development import ui_smoke_run
from grea.development.release import build
from grea.host import interactive, processes

pytestmark = pytest.mark.skipif(os.name == 'nt', reason='POSIX process groups')


def start(code='pass'):
    return subprocess.Popen([sys.executable, '-S', '-c', code], start_new_session=True, stdout=subprocess.PIPE)


@pytest.fixture
def ended():
    """The leader of its own group that has ended and that nobody has collected yet; macOS answers EPERM for it."""
    process = start()
    process.stdout.read()  # ends with the process
    while processes.started(process.pid) is not None:
        time.sleep(0.01)
    assert process.returncode is None
    yield process
    process.wait()
    process.stdout.close()


def refuse(pgid, number):
    raise PermissionError(1, 'Operation not permitted')


@pytest.mark.parametrize('stop', [
    runner.terminate, lambda process: interactive.signal_owned(process, 'SIGTERM'), build.stop, ui_smoke_run._stop],
    ids=['runner', 'interactive', 'release build', 'interface smoke'])
def test_an_ended_group_that_is_not_collected_yet_stops_without_an_error(ended, stop):
    if stop is ui_smoke_run._stop:  # it ends between the question whether it runs and the signal
        ended = SimpleNamespace(pid=ended.pid, stdin=None, poll=lambda: None, wait=ended.wait)
    stop(ended)
    assert ended.wait(timeout=5) == 0


def test_a_signal_tells_whether_anything_of_the_group_still_runs(ended):
    # Linux still accepts a signal for a process that has ended and was not collected.
    assert processes.signal_group(ended.pid, 0) is (sys.platform != 'darwin')
    ended.wait()
    assert processes.signal_group(ended.pid, 0) is False
    process = start('import time; print(1, flush=True); time.sleep(60)')
    process.stdout.readline()
    assert processes.signal_group(process.pid, 0) is True
    runner.terminate(process)
    assert process.poll() == -signal.SIGTERM
    process.stdout.close()


def test_a_running_program_that_may_not_be_signalled_is_reported(monkeypatch):
    process = start('import time; print(1, flush=True); time.sleep(60)')
    process.stdout.readline()
    try:
        with monkeypatch.context() as patched:
            patched.setattr(processes.os, 'killpg', refuse)
            with pytest.raises(PermissionError):
                processes.signal_group(process.pid, signal.SIGTERM)
        # The system tells nothing about another user's process, so it looks like one that has ended.
        with monkeypatch.context() as patched:
            patched.setattr(processes.os, 'killpg', refuse)
            patched.setattr(processes.os, 'kill', refuse)
            patched.setattr(processes, 'started', lambda pid: None)
            with pytest.raises(PermissionError):
                processes.signal_group(process.pid, signal.SIGTERM)
        assert process.poll() is None
    finally:
        runner.terminate(process)
        process.stdout.close()
