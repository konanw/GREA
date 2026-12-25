"""Processor time and memory of a process, on every system."""

import os
import subprocess
import sys

from grea.host import processes

WORK = "import sys, time\nheld = bytearray(60_000_000)\nend = time.process_time() + 0.5\nwhile time.process_time() < end: pass\nprint('ready', flush=True)\nsys.stdin.read()"


def test_a_running_process_is_measured_and_an_ended_one_is_not():
    argv, environment = processes.direct_interpreter([sys.executable, "-c", WORK], dict(os.environ))
    child = subprocess.Popen(argv, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "ready"
        seconds, memory = processes.usage(child.pid)
        assert 0.3 <= seconds < 30 and 50_000_000 < memory < 1_000_000_000
    finally:
        child.communicate()
    assert processes.usage(child.pid) is None


def test_processor_times_of_ps():
    assert [processes._clock(t) for t in ("0:01.50", "12:30", "1:02:03", "2-01:00:00")] == [1.5, 750, 3723, 176400]
