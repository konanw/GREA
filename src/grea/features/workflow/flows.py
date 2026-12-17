"""Registry of executable flows: what run-resume can continue."""

from pathlib import Path

from grea.kernel.errors import fail

STEP_NAMES = {"to-project": ("convert", "import", "check")}


def step_names():
    return sorted({name for names in STEP_NAMES.values() for name in names})


def module_of(name):
    if name == "to-project":
        from . import to_project

        return to_project
    fail("FLOW_UNKNOWN", name, "这个版本的 GREA 没有该流程。")


def resume(run, start=None, editor_path=None):
    from .flow_runner import Flow

    root = Path(run).expanduser().resolve()
    document = Flow.document_at(root)
    module = module_of(document["flow"])
    flow = Flow(root, document, module.steps())
    if reason := module.settle(flow, editor_path):
        return module.blocked(reason, run=str(root), inferred=document["inferred"])
    return flow.run(start=start)
