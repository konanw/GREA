"""Analyze recovery command declarations and orchestration.

Algorithms and transaction guards remain in grea.recovery.
"""

from grea.contracts.command import StageActions

actions = StageActions("recovery")


@actions.declare("research-matrix", route="matrix")
def _research_matrix_parameters(sub):
    p = sub.add_parser(
        "research-matrix", help="Discover every game folder of an analysis root without converting or following external sources"
    )
    p.add_argument("--root", required=True, help="Analysis root that holds one folder per game; it is only read")
    p.add_argument("--out", required=True, help="New directory for the matrix of discovered games")


@actions.handle("research-matrix")
def _research_matrix(args, *, usage_parser):
    from grea.recovery.evidence.research_cases import discover

    return (discover(args.root, args.out), 0)


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


