"""Compatibility forwarder: this module moved to ``grea.kernel.safe_paths`` in 1.2.0.

Retire once no external tool imports ``grea.safe_paths``.
"""
import sys

from grea.kernel import safe_paths as _module

sys.modules[__name__] = _module
