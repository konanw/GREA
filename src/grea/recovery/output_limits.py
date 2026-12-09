"""Recovery binding of ``grea.kernel.output_limits``: failures raise ``ParseError``."""
from grea.kernel.output_limits import (  # noqa: F401 - re-exported policy constants
    BUILD_FILE_BYTES, CHUNK_BYTES, FILE_BYTES, MANIFEST_BYTES, MANIFEST_NODES, PROJECT_BYTES,
    SELECTION_BYTES, SELECTION_FILES, WHOLE_BYTES, WHOLE_FILES, OutputLimits, policy,
)
from .sources.compiled import fail


def _safe(path):
    from .io import safe
    return safe(path)


_limits = OutputLimits(fail, _safe, '.grea-recovery-copy-')
check_inventory, check_project_inventory = _limits.check_inventory, _limits.check_project_inventory
digest_file, copy_verified = _limits.digest_file, _limits.copy_verified
