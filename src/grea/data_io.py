"""Compatibility forwarder: this module moved to ``grea.kernel.data_io`` in 1.2.0.

Retire once no external tool imports ``grea.data_io``.
"""
import sys

from grea.kernel import data_io as _module

sys.modules[__name__] = _module
