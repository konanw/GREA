"""Registry of executable flows: what run-resume can continue."""

from pathlib import Path

from grea.kernel.errors import fail

STEP_NAMES = {"to-project": ("assemble", "prepare", "convert", "import", "check", "report"), "to-player": ("copy", "build", "package", "smoke", "suite"),
              "analyze": ("scan", "captures", "gameplay", "animations", "report")}


def step_names():
    return sorted({name for names in STEP_NAMES.values() for name in names})


def module_of(name):
    if name == "to-project":
        from . import to_project

        return to_project
    if name == "to-player":
        from . import to_player

        return to_player
    if name == "analyze":
        from . import analyze

        return analyze
    if name == "acceptance":
        from . import acceptance

        return acceptance
    fail("FLOW_UNKNOWN", name, "这个版本的 GREA 没有该流程。")


def opened(root):
    from .flow_runner import Flow

    document = Flow.document_at(root)
    module = module_of(document["flow"])
    return getattr(module, "FLOW", Flow)(root, document, module.steps(document))


def resume(run, start=None, editor_path=None, detach=False):
    from .editors import settle

    root = Path(run).expanduser().resolve()
    flow = opened(root)
    module = module_of(flow.document["flow"])
    flow.known_step(start)
    if getattr(module, "EDITOR", True) and (reason := settle(flow, editor_path)):
        return module.blocked(reason, run=str(root), inferred=flow.document["inferred"])
    if not detach:
        return flow.run(start=start)
    from .background import launch

    with flow.locked():  # Refuses a second run here, where the caller sees it, and keeps the new settings.
        pass
    return launch(flow, start=start), 0
