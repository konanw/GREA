"""How busy the machine is: the system's one-minute load average, sampled while something runs."""

import os
import threading
import time

SECONDS = 10


def now():
    """The load average, or None where the system has none (Windows)."""
    try:
        return round(os.getloadavg()[0], 1)
    except (AttributeError, OSError):
        return None


class Sampler:
    """Samples [wall clock, load] from entering to leaving, both ends included."""

    def __init__(self):
        self.rows, self.done = [], threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _take(self):
        if (value := now()) is not None:
            self.rows.append([round(time.time(), 1), value])

    def _run(self):
        while not self.done.wait(SECONDS):
            self._take()

    def __enter__(self):
        self._take()
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.done.set()
        self.thread.join()
        self._take()


def summary(rows):
    values = [value for _, value in rows]
    return dict(mean=round(sum(values) / len(values), 1), peak=max(values)) if values else None


def exceeded(rows, limit, begun=None, ended=None):
    """Whether the load was above the limit at some time between two moments; the average lags, hence the margin."""
    margin = 2 * SECONDS
    return any(value > limit for at, value in rows if (begun is None or at >= begun - margin) and (ended is None or at <= ended + margin))
