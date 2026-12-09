"""Recovery binding of ``grea.kernel.candidate_snapshot``: failures raise ``ParseError``."""
from grea.kernel.candidate_snapshot import PROFILES, CandidateSnapshots  # noqa: F401
from .sources.compiled import fail
from . import io, output_limits
from .owned_fs import RootReader

_snapshots = CandidateSnapshots(fail, io, output_limits, RootReader)
snapshot, verify = _snapshots.snapshot, _snapshots.verify
