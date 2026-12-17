"""Run bundle readers in the UnityPy provider when this process has no UnityPy.

An installed plugin keeps UnityPy in an environment of its own, so a reader that does `import UnityPy` must run there.
Each worker process serves one call at a time over pickled messages; the reader is named, never sent as code."""
import importlib
import importlib.util
import os
import pickle
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))


class ReaderError(Exception):
    """A reader failed in the provider. The message already names the original exception type."""


def in_process(python):
    """True when readers run here: UnityPy is installed in this environment, or no provider was given."""
    return python is None or importlib.util.find_spec("UnityPy") is not None


class _Worker:
    def __init__(self, python):
        # The provider's virtual environment is found through the unresolved interpreter path.
        self.process = subprocess.Popen([str(python), "-I", "-B", "-X", "utf8", str(Path(__file__).resolve())],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def call(self, function, args):
        try:
            pickle.dump((function.__module__, function.__qualname__, args), self.process.stdin)
            self.process.stdin.flush()
            succeeded, value = pickle.load(self.process.stdout)
        except (OSError, EOFError, pickle.UnpicklingError) as error:
            self.close()
            raise ReaderError(f"UnityPy provider stopped with exit code {self.process.returncode}") from error
        if not succeeded:
            raise ReaderError(value)
        return value

    def close(self):
        for stream in (self.process.stdin, self.process.stdout):
            try:
                stream.close()
            except OSError:
                pass
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


@contextmanager
def bundle_reader(python=None):
    """Yield `call(reader, *args)`. Threads that share it get one provider process each."""
    if in_process(python):
        yield lambda reader, *args: reader(*args)
        return
    local, workers = threading.local(), []

    def call(reader, *args):
        worker = getattr(local, "worker", None)
        if worker is None or worker.process.poll() is not None:
            worker = local.worker = _Worker(python)
            workers.append(worker)
        return worker.call(reader, args)
    try:
        yield call
    finally:
        for worker in workers:
            worker.close()


def serve():
    # Keep the message stream to ourselves: anything a reader prints goes to stderr.
    replies = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    while True:
        try:
            module, name, args = pickle.load(sys.stdin.buffer)
        except EOFError:
            return
        try:
            reply = True, getattr(importlib.import_module(module), name)(*args)
            data = pickle.dumps(reply)
        except Exception as error:
            data = pickle.dumps((False, f"{type(error).__name__}: {error}"))
        replies.write(data)
        replies.flush()


if __name__ == "__main__":
    serve()
