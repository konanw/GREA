"""Ui development command declarations and orchestration.

Algorithms and transaction guards remain in grea.development.
"""

from grea.contracts.command import StageActions

actions = StageActions("development")


@actions.declare("ui", route="")
def _ui_parameters(sub):
    ui = sub.add_parser("ui").add_subparsers(dest="action", required=True)
    uinspect = ui.add_parser("inspect")
    for flag in ("project", "spec", "out", "editor-path"):
        uinspect.add_argument("--" + flag, required=True)
    uinspect.add_argument("--timeout", type=int, default=600)
    urepair = ui.add_parser("repair-plan")
    for flag in ("project", "snapshot", "spec", "out"):
        urepair.add_argument("--" + flag, required=True)
    uanalyze = ui.add_parser("analyze")
    for flag in ("snapshot", "spec", "out"):
        uanalyze.add_argument("--" + flag, required=True)


@actions.handle("ui")
def _ui(a):
    if a.action == "repair-plan":
        from grea.development.ui_repairs import plan

        return plan(a.project, a.snapshot, a.spec, a.out)
    from grea.development.ui_inspection import inspect, analyze

    if a.action == "inspect":
        return inspect(a.project, a.spec, a.out, a.editor_path, a.timeout)
    from grea.kernel.io import read, load, new_output, write_json

    data = analyze(load(read(a.snapshot)), load(read(a.spec)))
    data["provenance"] = "caller-supplied snapshot; collection origin not authenticated"
    stage = new_output(a.out, [a.snapshot, a.spec])
    write_json(stage / "ui-report.json", data)
    return dict(data, report=str(stage / "ui-report.json"))


@actions.declare("wiring")
def _wiring_parameters(sub):
    wiring = sub.add_parser("wiring").add_subparsers(dest="action", required=True).add_parser("plan")
    for flag in ("project", "snapshot", "spec", "out"):
        wiring.add_argument("--" + flag, required=True)


@actions.handle("wiring")
def _wiring(a):
    from grea.development.wiring import plan

    return plan(a.project, a.snapshot, a.spec, a.out)


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


