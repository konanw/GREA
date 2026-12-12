"""Shared syntax limits for C# rewrite candidates."""

from grea.kernel.errors import fail

HELPER = "GreaExpressionComplexity.cs"
LIMITS = (
    ("max-expression-depth", "maxExpressionDepth", 128, "Nested expression nodes"),
    ("max-binary-chain", "maxBinaryChain", 96, "Consecutive binary operators"),
    ("max-statement-depth", "maxStatementDepth", 64, "Nested statements, excluding blocks"),
)
DEFAULT_EXPRESSION_DEPTH, DEFAULT_BINARY_CHAIN, DEFAULT_STATEMENT_DEPTH = (limit[2] for limit in LIMITS)


def request_limits(max_expression_depth, max_binary_chain, max_statement_depth):
    values = (max_expression_depth, max_binary_chain, max_statement_depth)
    result = {}
    for (flag, key, _, _), value in zip(LIMITS, values, strict=True):
        if type(value) is not int or not 1 <= value <= 2_147_483_647:
            fail("REWRITE_COMPLEXITY_LIMIT", "--" + flag, "Expected a positive 32-bit integer")
        result[key] = value
    return result
