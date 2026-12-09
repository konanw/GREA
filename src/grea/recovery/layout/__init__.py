"""Single authority for generated project paths and names: the 2.x project layout (docs/PROJECT-SPEC.md)."""
from .standard import VERSION,locate
from .allocate import LayoutPlanner
from .overrides import load_overrides
