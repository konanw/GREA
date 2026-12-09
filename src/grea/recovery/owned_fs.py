"""Recovery binding of ``grea.kernel.owned_fs``: failures raise ``ParseError``."""
from grea.kernel.owned_fs import root_reader
from .sources.compiled import fail
from .io import safe

RootReader = root_reader(fail, safe)
