"""Case directory primitives shared by cases and case_revisions: location, baseline, lock and records."""
import contextlib
import json
import time
from grea.host.paths import Path
from .common import GreaError, digest
from .host.files import is_link

def locate(path):
    path=Path(path).expanduser()
    if path.name!='.grea':path=path/'.grea'
    if is_link(path) or not (path/'case.json').is_file():raise GreaError('CASE_NOT_FOUND','No case at the requested project.',details={'path':str(path)})
    return path.resolve()

def load_case(root):
    value=json.loads((root/'case.json').read_text(encoding='utf-8'))
    claim=value.copy();fingerprint=claim.pop('case_id',None)
    if not fingerprint or fingerprint!='case_'+digest(claim):raise GreaError('TAMPERED_CASE','Case baseline digest does not match.')
    return value

@contextlib.contextmanager
def locked(root, write=True):
    from .host.files import file_lock
    lock=root/'.lock'
    if is_link(lock):raise GreaError('INVALID_CASE','Case lock may not be a symlink.')
    if not lock.is_file():raise GreaError('INVALID_CASE','Case lock file is missing.')
    with file_lock(lock, write=write):yield

def read_record(path,prefix):
    if is_link(path):raise GreaError('TAMPERED_EVIDENCE','Record is a symlink.')
    value=json.loads(path.read_text(encoding='utf-8'));body=value.copy();rid=body.pop('id',None)
    if rid!=prefix+digest(body):raise GreaError('TAMPERED_EVIDENCE','Record content does not match its ID.',details={'record':str(path)})
    return value

def next_order(root, directory, prefix):
    """Allocate strict append order while the caller holds the Case write lock."""
    previous = (read_record(path, prefix)['order_ns'] for path in (root/directory).glob('*.json'))
    return max(time.time_ns(), max(previous, default=-1) + 1)

def required_kinds(mode,dimension):
    if dimension=='visual':return {'approved_design','candidate_runtime'} if mode in ('reskin','evolve','feature','tuning','prototype') else {'original_runtime','candidate_runtime'}
    if dimension=='rules' and mode in ('evolve','feature','tuning','prototype'):return {'original_static','test_report'}
    if dimension in ('runtime','platform'):return {'candidate_runtime'}
    if dimension=='performance':return {'test_report','candidate_runtime'}
    return {'test_report'}
