"""Use physical temporary paths in tests of no-symlink input contracts."""
from pathlib import Path
import tempfile


def pytest_configure():
    # On macOS the ordinary TMPDIR can have a symlink in a system-owned ancestor.
    tempfile.tempdir = str(Path(tempfile.gettempdir()).resolve())
