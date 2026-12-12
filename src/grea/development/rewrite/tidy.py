"""Run the compile-gated Roslyn cleanup rules."""
from pathlib import Path

from grea.development.rewrite.delift import rewrite_source
from grea.kernel.errors import fail
from . import complexity

RULES = ("float-bits", "copy", "closures", "casts", "boxing", "initializers")
HELPERS = ("GreaRewriteTidy.cs", "GreaTidyValues.cs", "GreaTidyClosures.cs", complexity.HELPER)


def rewrite(source, manifest, report, *, output=None, in_place=False, dry_run=False, enabled=(), disabled=(),
            name_map=None, toolchain=None, max_expression_depth=complexity.DEFAULT_EXPRESSION_DEPTH,
            max_binary_chain=complexity.DEFAULT_BINARY_CHAIN, max_statement_depth=complexity.DEFAULT_STATEMENT_DEPTH):
    unknown = (set(enabled) | set(disabled)) - set(RULES)
    if unknown:
        fail("TIDY_RULE", ", ".join(sorted(unknown)), "Unknown cleanup rule")
    rules = [rule for rule in RULES if (not enabled or rule in enabled) and rule not in disabled]
    if name_map is None:
        name_map = Path(report).with_name(Path(report).name + ".names.json")
    limits = complexity.request_limits(max_expression_depth, max_binary_chain, max_statement_depth)
    return rewrite_source(source, manifest, report, output=output, in_place=in_place, dry_run=dry_run,
                          toolchain=toolchain, rules=rules, name_map=name_map, helpers=HELPERS,
                          complexity_limits=limits)
