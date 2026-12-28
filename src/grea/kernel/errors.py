"""Structured failures and bounded JSON value checks.

``DevelopmentError`` (raised through ``fail``) is the default failure domain of the
module-level kernel helpers; recovery binds the same helpers to ``ParseError``.
Extracted from the original recovery tool; MIT notice in licenses/RECOVERY-ORIGIN-MIT.txt.
"""
import math
from pathlib import Path


class DevelopmentError(ValueError):
    def __init__(self, code, location, message, status=None):
        super().__init__(f"{code} at {location}: {message}")
        self.code, self.location, self.message = code, str(location), message
        self.status = status or ('failed' if any(x in code for x in ('_FAILED','TIMEOUT','_READBACK','UNEXPECTED_CHANGE','BUILD_SOURCE_DRIFT')) else 'blocked')
        if self.status not in ('blocked','failed'):raise ValueError('Invalid error status')

    def as_dict(self):
        return dict(code=self.code, location=self.location, message=self.message,status=self.status,
                    retry='new_plan_after_resolving_precondition' if self.status=='blocked' else 'inspect_transaction_before_retry')


def said(error):
    """The words of an error; the key that a KeyError holds says nothing by itself."""
    if type(error) is not KeyError or len(error.args) != 1:
        return str(error)
    trace = error.__traceback__
    while trace and trace.tb_next:
        trace = trace.tb_next
    place = f" ({Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno})" if trace else ""  # In case the fault is ours
    return f"The input has no {error.args[0]!r}{place}"


def fail(code, location, message, status=None):
    raise DevelopmentError(code, location, message,status)




def json_budget(document, fail, max_depth=96, max_nodes=500000, *,
                nonfinite="Non-finite number", surrogate="Unpaired Unicode surrogate"):
    """Reject non-finite numbers, lone surrogates and oversized documents through ``fail``."""
    pending = [(document, 0)]
    count = 0
    while pending:
        value, depth = pending.pop()
        count += 1
        if isinstance(value, float) and not math.isfinite(value):
            fail("INVALID_NUMBER", "$", nonfinite)
        if isinstance(value, str):
            try:
                value.encode("utf-8")
            except UnicodeError:
                fail("INVALID_UNICODE", "$", surrogate)
        if depth > max_depth or count > max_nodes:
            fail("BUDGET_EXCEEDED", "$", "Depth or value budget exceeded")
        if isinstance(value, list):
            pending.extend((x, depth + 1) for x in value)
        elif isinstance(value, dict):
            pending.extend((x, depth + 1) for pair in value.items() for x in pair)


def budget(document, max_depth=96, max_nodes=500000):
    json_budget(document, fail, max_depth, max_nodes)
