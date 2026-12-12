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
    uparity = ui.add_parser("source-parity", help="Check a Player UI tree (probe inspect-tree) against the converted source components")
    uparity.add_argument("--tree", required=True, help="Node list from the play probe inspect-tree op")
    uparity.add_argument("--out", required=True)
    uparity.add_argument("--expected", help="JSON object: source component type -> Unity class name that must play it")
    uvisual = ui.add_parser("visual-audit", help="Check how a Player UI tree (probe inspect-tree visual fields) looks: white blocks, tiny or overlapping text, lost sprites")
    uvisual.add_argument("--tree", required=True, help="Node list from the play probe inspect-tree op (or an object with nodes, screen, window)")
    uvisual.add_argument("--out", required=True)
    uvisual.add_argument("--screenshot", help="PNG of the same frame; confirms white blocks by their pixels")
    uvisual.add_argument("--source-map", help="Source visual map from ui visual-source-map (source node id -> font size, color, sprite frame)")
    uvisual.add_argument("--exemptions", help="JSON list of {path, window?, rules?, reason}; path and window are globs")
    uvisual.add_argument("--thresholds", help="JSON object overriding default thresholds")
    uvisual.add_argument("--window", help="Window name the exemptions match against (default: the tree file's window)")
    usource = ui.add_parser("visual-source-map", help="Source visual map for visual-audit from a recovery IR or target plan")
    usource.add_argument("--ir", required=True, help="Normalized recovery IR (normalize/ir.json) or a target plan with nodes and components")
    usource.add_argument("--out", required=True)
    uframes = ui.add_parser("frame-compare", help="Compare two frame sequences frame by frame (SSIM, pixel difference, strip image)")
    uframes.add_argument("--reference", required=True, help="Folder of reference PNG frames (e.g. a recording exported frame by frame)")
    uframes.add_argument("--test", required=True, help="Folder of test PNG frames (e.g. a play probe capture-sequence folder)")
    uframes.add_argument("--out", required=True)
    uframes.add_argument("--reference-region", help="x0,y0,x1,y1 in pixels or fractions (origin top-left), fit-width or fit-height")
    uframes.add_argument("--test-region", help="x0,y0,x1,y1 in pixels or fractions (origin top-left)")
    uframes.add_argument("--reference-fps", type=float)
    uframes.add_argument("--test-fps", type=float, help="Default: the test folder's sequence.json, else 60")
    uframes.add_argument("--align", choices=("start", "auto"), default="start")
    uframes.add_argument("--reference-start", type=int, default=0, help="Reference frame of the start event (align start)")
    uframes.add_argument("--test-start", type=int, default=0, help="Test frame of the start event")
    uframes.add_argument("--search", type=int, default=120, help="Reference frames searched for the start (align auto)")
    uframes.add_argument("--width", type=int, default=180, help="Comparison width in pixels")
    uframes.add_argument("--strip-every", type=int, help="Pairs per strip column (default: at most 40 columns)")
    uframes.add_argument("--top", type=int, default=5, help="Worst pairs written side by side")
    uframes.add_argument("--ssim-threshold", type=float, default=0.8)
    uanalyze = ui.add_parser("analyze")
    for flag in ("snapshot", "spec", "out"):
        uanalyze.add_argument("--" + flag, required=True)


@actions.handle("ui")
def _ui(a):
    if a.action == "repair-plan":
        from grea.development.ui_repairs import plan

        return plan(a.project, a.snapshot, a.spec, a.out)
    if a.action == "visual-audit":
        from grea.development.ui_visual_audit import run as visual

        return visual(a.tree, a.out, a.screenshot, a.source_map, a.exemptions, a.thresholds, a.window)
    if a.action == "visual-source-map":
        from grea.development.ui_visual_audit import run_source_map

        return run_source_map(a.ir, a.out)
    if a.action == "frame-compare":
        from grea.development.frame_compare import compare

        return compare(a.reference, a.test, a.out, a.reference_region, a.test_region, a.reference_fps, a.test_fps, a.align,
                       a.reference_start, a.test_start, a.search, a.width, a.strip_every, a.top, a.ssim_threshold)
    if a.action == "source-parity":
        from grea.development.ui_parity import run

        return run(a.tree, a.out, a.expected)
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


