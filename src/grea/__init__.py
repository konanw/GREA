"""Shared contracts and thin routing for the GREA CLI, MCP and game recovery workflows."""
__version__ = "2.2.0"

# GREA reads, hashes and copies its own files through the same strict path checks
# that reject symbolic links in user input.  When GREA itself is installed below
# a linked directory, resolve that install location once here, so every module
# below sees its real path; the checks on user input stay unchanged.
import os as _os

__path__[:] = [_os.path.realpath(_entry) for _entry in __path__]
__file__ = _os.path.realpath(__file__)
del _os
