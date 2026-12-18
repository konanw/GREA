"""Turn a termination request into an ordinary exit, so that ``finally`` blocks end the processes a command started."""

import contextlib
import signal
import threading


@contextlib.contextmanager
def exit_on_terminate():
    """A no-op outside the main thread, where Python cannot install signal handlers."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def leave(number, frame):
        raise SystemExit(128 + number)

    previous = signal.signal(signal.SIGTERM, leave)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)
