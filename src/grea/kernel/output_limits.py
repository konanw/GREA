"""Shared bounded output policy, independent from source decoder budgets.

Derived from the original recovery tool's frozen source; MIT notice in licenses/RECOVERY-ORIGIN-MIT.txt.
"""
from pathlib import Path
import hashlib
import os
import tempfile

from grea.kernel.errors import fail

MANIFEST_BYTES = 128 * 1024**2
MANIFEST_NODES = 8_000_000
FILE_BYTES = 512 * 1024**2
WHOLE_BYTES = 8 * 1024**3
# Unity puts all Resources textures of a Player into one file, so only the limit of the whole artifact applies to it.
BUILD_FILE_BYTES = WHOLE_BYTES
WHOLE_FILES = 500_000
PROJECT_BYTES = 64 * 1024**3
SELECTION_BYTES = 256 * 1024**2
SELECTION_FILES = 20_000
CHUNK_BYTES = 1024**2


def policy(manifest):
    whole = manifest.get('scopeMode') == 'whole-input'
    return dict(maxOwnedOutputBytes=WHOLE_BYTES if whole else SELECTION_BYTES,
                maxOwnedOutputFiles=WHOLE_FILES if whole else SELECTION_FILES,
                maxOwnedFileBytes=FILE_BYTES, maxManifestBytes=MANIFEST_BYTES)


class OutputLimits:
    """Inventory budgets, streaming digests and verified copies for one failure domain."""

    policy = staticmethod(policy)

    def __init__(self, fail, safe, copy_prefix):
        self.fail, self.safe, self.copy_prefix = fail, safe, copy_prefix

    def check_inventory(self, files, manifest, location):
        return self._check(files, policy(manifest), location)

    def check_project_inventory(self, files, location):
        """Bound an existing project's read-only inventory separately from a new export.

        A succession of small accepted generations can legitimately exceed one
        generation's output byte budget. File and count limits remain unchanged.
        This policy is not selectable by an incoming candidate manifest.
        """
        limits = dict(policy({'scopeMode': 'whole-input'}), maxOwnedOutputBytes=PROJECT_BYTES)
        return self._check(files, limits, location)

    def _check(self, files, limits, location):
        total = 0
        for row in files:
            size = row.get('bytes')
            if type(size) is not int or not 0 <= size <= limits['maxOwnedFileBytes']:
                self.fail('OUTPUT_FILE_BUDGET', location, 'Invalid or oversized owned file')
            total += size
        if total > limits['maxOwnedOutputBytes'] or len(files) > limits['maxOwnedOutputFiles']:
            self.fail('OUTPUT_BUDGET', location, 'Candidate exceeds shared output byte/file policy')
        return limits

    def digest_file(self, path, max_bytes=FILE_BYTES):
        """Hash without materializing file bytes; reject growth beyond the policy."""
        path = self.safe(path)
        digest = hashlib.sha256(); size = 0
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(CHUNK_BYTES), b''):
                size += len(chunk)
                if size > max_bytes:
                    self.fail('OUTPUT_FILE_BUDGET', str(path), 'File exceeds streaming byte budget')
                digest.update(chunk)
        return digest.hexdigest()

    def copy_verified(self, source, destination, expected, expected_bytes, atomic=True):
        """Bounded copy, verifying the actual stream before publishing it."""
        fail = self.fail
        source, destination = self.safe(source), self.safe(destination)
        if type(expected_bytes) is not int or not 0 <= expected_bytes <= FILE_BYTES:
            fail('OUTPUT_FILE_BUDGET', str(source), 'Invalid copy size')
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=self.copy_prefix, dir=destination.parent)
        temporary = Path(temporary); digest = hashlib.sha256(); size = 0
        try:
            with os.fdopen(fd, 'wb') as output, source.open('rb') as stream:
                for chunk in iter(lambda: stream.read(CHUNK_BYTES), b''):
                    size += len(chunk)
                    if size > expected_bytes:
                        fail('SOURCE_CHANGED', str(source), 'Copy exceeds declared file size')
                    digest.update(chunk); output.write(chunk)
                output.flush(); os.fsync(output.fileno())
            if size != expected_bytes or digest.hexdigest() != expected:
                fail('SOURCE_CHANGED', str(source), 'Copied bytes differ from declared identity')
            if not atomic and destination.exists():
                fail('OUTPUT_EXISTS', str(destination), 'Create-only copy destination exists')
            os.replace(temporary, destination)
        finally:
            if temporary.exists(): temporary.unlink()


def _safe(path):
    from grea.kernel.io import safe
    return safe(path)


_default = OutputLimits(fail, _safe, '.grea-development-copy-')
check_inventory, check_project_inventory = _default.check_inventory, _default.check_project_inventory
digest_file, copy_verified = _default.digest_file, _default.copy_verified
