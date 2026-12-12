"""pytest plugin: hash the results (or errors) of the outermost calls of chosen functions, per test and call.

    TRACE_TARGETS=pkg.module:Class.method,pkg.module:function TRACE_OUT=out.tsv \
      PYTHONPATH=src:scripts/refactor python -m pytest TESTS -p trace_calls

Run it once before and once after a refactor and compare the two files (`cmp`). Results are hashed after
normalizing pytest and tempfile directory names. A function that a registry captured at import time (before this
plugin loads) cannot be traced; such a target records no rows, which shows in the counts.

TRACE_TARGETS="pkg.module:Class.method,..."; TRACE_OUT=<tsv>. Recursive calls inside an outer call are not
recorded separately (their effect shows in the outer result).
"""
import dataclasses, hashlib, importlib, json, os, re
import pytest

OUT = os.environ['TRACE_OUT']
_current = {'test': None, 'n': 0}
_rows = []
_TMP = re.compile(r'/pytest-of-[^/]+/pytest-\d+/|/T/tmp[a-z0-9_]+/')


def canon(v):
    if isinstance(v, dict):
        return {'d': sorted(([canon(k), canon(x)] for k, x in v.items()), key=lambda kv: json.dumps(kv[0], sort_keys=True))}
    if isinstance(v, (list, tuple)):
        return [canon(x) for x in v]
    if isinstance(v, (set, frozenset)):
        return {'s': sorted(json.dumps(canon(x), sort_keys=True) for x in v)}
    if isinstance(v, (bytes, bytearray)):
        return {'b': hashlib.sha256(bytes(v)).hexdigest()}
    if isinstance(v, str):
        return _TMP.sub('/T/', v)
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        return {'dc': type(v).__name__, 'f': [[f.name, canon(getattr(v, f.name))] for f in dataclasses.fields(v)]}
    return {'r': type(v).__name__}


def install(spec):
    mod, qual = spec.split(':')
    if '.' in qual:
        cls_name, meth = qual.split('.')
        cls = getattr(importlib.import_module(mod), cls_name)
    else:  # a module-level function: callers must look it up on the module (or import it after this plugin)
        cls, meth = importlib.import_module(mod), qual
    original = getattr(cls, meth)
    depth = {'n': 0}

    def traced(*a, **k):
        if depth['n']:
            return original(*a, **k)
        depth['n'] += 1
        n = _current['n']
        _current['n'] += 1
        try:
            result = original(*a, **k)
        except Exception as error:
            _rows.append((_current['test'], n, qual, 'raise', type(error).__name__ + ':' + _TMP.sub('/T/', str(error))[:300]))
            raise
        finally:
            depth['n'] -= 1
        body = json.dumps(canon(result), sort_keys=True)
        _rows.append((_current['test'], n, qual, 'ok', hashlib.sha256(body.encode()).hexdigest()))
        return result
    setattr(cls, meth, traced)


for spec in os.environ['TRACE_TARGETS'].split(','):
    install(spec)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    _current['test'], _current['n'] = item.nodeid, 0


def pytest_sessionfinish(session):
    with open(OUT, 'w') as f:
        for row in _rows:
            f.write('\t'.join(map(str, row)) + '\n')
