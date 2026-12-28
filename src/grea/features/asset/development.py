"""Asset development command declarations and orchestration.

Algorithms and transaction guards remain in grea.development.
"""

from grea.contracts.command import StageActions

actions = StageActions("development")


@actions.declare("image")
def _image_parameters(sub):
    image = sub.add_parser("image").add_subparsers(dest="action", required=True)
    image_inspect = image.add_parser("inspect")
    image_inspect.add_argument("--input", required=True)
    compress = image.add_parser("compress")
    compress.add_argument("--input", required=True)
    compress.add_argument("--output", required=True)
    compress.add_argument("--apply", action="store_true")
    compress.add_argument("--expected-source")


@actions.handle("image")
def _image(a):
    from grea.development.images import inspect, compress

    return inspect(a.input) if a.action == "inspect" else compress(a.input, a.output, a.apply, a.expected_source)


@actions.declare("resource")
def _resource_parameters(sub):
    resources = sub.add_parser("resource").add_subparsers(dest="action", required=True)
    ri = resources.add_parser("image-inspect")
    ri.add_argument("--input", required=True)
    rp = resources.add_parser("image-produce")
    rp.add_argument("--input", required=True)
    rp.add_argument("--out", required=True)
    rp.add_argument("--policy", required=True)
    rp.add_argument("--expected-source", required=True)
    rv = resources.add_parser("validate-step")
    rv.add_argument("--project", required=True)
    rv.add_argument("--spec", required=True)


@actions.handle("resource")
def _resource(a):
    from grea.development.resources import inspect_image, produce_image, validate_step, declared_paths
    from grea.kernel.io import load, read

    if a.action == "image-inspect":
        return dict(status="ok", **inspect_image(a.input))
    if a.action == "image-produce":
        return produce_image(a.input, a.out, load(read(a.policy)), a.expected_source)
    document = load(read(a.spec))  # declared_paths checks the step as it was written, not the prepared one
    return dict(status="ok", step=validate_step(document), paths=declared_paths(a.project, document), native="not_run")


@actions.declare("references")
def _references_parameters(sub):
    refs = sub.add_parser("references")
    refs.add_argument("--project", required=True)
    refs.add_argument("--out", required=True)
    refs.add_argument("--cache")
    refs.add_argument("--text-budget-gib", type=int, help="Total text read budget, 1..64 GiB (default 2); files are streamed one at a time")


@actions.handle("references")
def _references(a):
    from grea.development.references import inspect_graph

    result = inspect_graph(a.project, a.out, a.cache, text_budget_gib=a.text_budget_gib)
    return dict(
        status=result["status"],
        report=result["report"],
        counts=result["counts"],
        timingMs=result["timingMs"],
        indexedGuids=len(result["guidToPath"]),
        dependencySources=len(result["dependencies"]),
        literalLoads=len(result["literalLoads"]),
        unknownDynamicLoads=len(result["unknownDynamicLoads"]),
        unresolvedJsonStrings=len(result["unresolvedJsonStrings"]),
        unresolvedGuids=result["unresolvedGuids"],
        limitations=result["limitations"],
    )


@actions.declare("stage-native-references")
def _stage_native_references_parameters(sub):
    refs = sub.add_parser("stage-native-references", help="Stage exact Unity YAML reference substitutions from an Editor object map")
    refs.add_argument("--project", required=True)
    refs.add_argument("--spec", required=True)
    refs.add_argument("--out", required=True)


@actions.handle("stage-native-references")
def _stage_native_references(a):
    from grea.development.native_reference_stage import stage

    return stage(a.project, a.spec, a.out)


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


