"""Project recovery command declarations and orchestration.

Algorithms and transaction guards remain in grea.recovery.
"""

import sys
from grea.recovery.pipeline import incremental
from pathlib import Path

from grea.contracts.command import StageActions

actions = StageActions("recovery")


@actions.declare("merge-conversion")
def _merge_conversion_parameters(sub):
    p = sub.add_parser("merge-conversion", help="Merge converted assets into a fresh Unity project copy with GUID and MonoScript rebinding")
    p.add_argument("--manifest", required=True)
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--output", required=True)


def conversion_merge_hooks():
    """(script GUIDs of the project's packages, repairs of the merged copy) for ``grea.development.conversion_merge``."""
    from grea.common import GreaError
    from grea.providers import unitypy_python
    from grea.recovery.unity.unity_export_repairs import repair_merged
    from .third_party_scripts import ugui_catalog

    def package_scripts(project):
        return {name: guid for assembly in ugui_catalog(project).values() for name, guid in assembly.items()}

    def repair(candidate, directories, baseline):
        try:
            python = unitypy_python()
        except GreaError:  # the merged project is kept; its receipt reports every bundle as unreadable
            python = None
        return repair_merged(candidate, directories, baseline, python=python)

    return package_scripts, repair


@actions.handle("merge-conversion")
def _merge_conversion(args, *, usage_parser):
    from grea.development.conversion_merge import merge

    result = merge(args.manifest, args.expected_manifest, args.output, *conversion_merge_hooks())
    return result, int(result["status"] == "partial")


@actions.declare("adopt", route=None)
def _adopt_parameters(sub):
    p = sub.add_parser("adopt", help="Legacy three-way asset adoption; new transactions use grea develop adopt")
    p.add_argument("--candidate", help="Frozen incoming package or Unity-source project")
    p.add_argument("--target", help="Existing owned development project; never the source export")
    p.add_argument("--baseline", help="Explicit frozen common generation for first adoption")
    p.add_argument(
        "--lineage", help="Explicit stable game namespace for Unity-source exports without their own namespace"
    )
    p.add_argument("--plan", help="Previously reviewed adoption-plan.json; required for execution")
    p.add_argument("--expected-plan", help="Exact SHA256 of the reviewed adoption plan")
    p.add_argument("--execute", action="store_true")
    p.add_argument("--editor-path", help="Existing exact target Editor executable")
    p.add_argument("--budget-seconds", type=int, default=1200)
    p.add_argument("--out", required=True)


@actions.handle("adopt")
def _adopt(args, *, usage_parser):
    print("Legacy adoption command. For new development transactions use grea develop adopt.", file=sys.stderr)
    if args.execute:
        if (
            not args.plan
            or not args.expected_plan
            or (not args.editor_path)
            or any((args.candidate, args.target, args.baseline, args.lineage))
        ):
            usage_parser.error(
                "adopt --execute requires --plan --expected-plan --editor-path and no candidate/target/baseline"
            )
        from grea.recovery.adoption_native import execute

        result = execute(args.plan, args.out, args.editor_path, args.budget_seconds, args.expected_plan)
    else:
        if not args.candidate or not args.target or any((args.plan, args.expected_plan, args.editor_path)):
            usage_parser.error("adopt preview requires --candidate --target and optional --baseline")
        from grea.recovery.adoption import preview

        result = preview(args.candidate, args.target, args.out, args.baseline, args.lineage)
    return (result, 1 if result["status"] == "blocked" else 0)


@actions.declare("adopt-recover", route=None)
def _adopt_recover_parameters(sub):
    p = sub.add_parser(
        "adopt-recover",
        help="Deprecated compatibility: recover an existing adoption transaction; legacy transaction recovery",
    )
    p.add_argument("--transaction", required=True)
    p.add_argument("--editor-path", required=True)
    p.add_argument("--budget-seconds", type=int, default=1200)


@actions.handle("adopt-recover")
def _adopt_recover(args, *, usage_parser):
    print("Legacy adoption recovery. Use the implementation recorded in the original transaction.", file=sys.stderr)
    from grea.recovery.adoption_native import recover

    result = recover(args.transaction, args.editor_path, args.budget_seconds)
    return (result, 0)


@actions.declare("layout-migration")
def _layout_migration_parameters(sub):
    p = sub.add_parser(
        "layout-migration",
        help="Old candidate path -> new candidate path for every shared GUID/UUID, for AssetDatabase.MoveAsset in adopted projects",
    )
    p.add_argument("--from", dest="old", required=True)
    p.add_argument("--to", dest="new", required=True)
    p.add_argument("--out", required=True)


@actions.handle("layout-migration")
def _layout_migration(args, *, usage_parser):
    from grea.recovery.layout.records import migration

    return (migration(args.old, args.new, args.out), 0)


@actions.declare("project-model")
def _project_model_parameters(sub):
    p = sub.add_parser(
        "project-model", help="Inspect explicit target asset path slots and identity without moving files"
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--out", required=True)


@actions.handle("project-model")
def _project_model(args, *, usage_parser):
    from grea.recovery.pipeline.project_model import inspect as project_model

    return (project_model(args.candidate, args.out), 0)


@actions.declare("native-finish-plan")
def _native_finish_plan_parameters(sub):
    p = sub.add_parser(
        "native-finish-plan",
        help="Prepare incremental source Scene export and SHRINK evidence using existing native assets",
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--exclude-scene", action="append", default=[])


@actions.handle("native-finish-plan")
def _native_finish_plan(args, *, usage_parser):
    from grea.recovery.cocos.cocos_native_finish import prepare

    return (prepare(args.candidate, args.out, args.exclude_scene), 0)


@actions.declare("native-finish")
def _native_finish_parameters(sub):
    p = sub.add_parser(
        "native-finish", help="Plan or execute one bounded incremental finish in an explicitly owned native project"
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--preparation", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--editor-path", required=True)
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--budget-seconds", type=int, default=600)
    p.add_argument("--deadline-utc", required=True)
    p.add_argument("--window-end-utc", required=True)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--previous-execution")


@actions.handle("native-finish")
def _native_finish(args, *, usage_parser):
    from grea.recovery.cocos.cocos_native_finish import execute as native_finish

    result = native_finish(
        args.candidate,
        args.preparation,
        args.out,
        args.editor_path,
        args.expected_manifest,
        args.budget_seconds,
        args.deadline_utc,
        args.window_end_utc,
        args.execute,
        args.previous_execution,
    )
    return (result, 0 if result["status"] in ("planned", "completed") else 1)


@actions.declare("native-import")
def _native_import_parameters(sub):
    p = sub.add_parser(
        "native-import", help="Plan or explicitly execute a bounded Unity/Creator import in a fresh copy"
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--editor-path", required=True)
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--budget-seconds", type=int, default=600)
    p.add_argument("--deadline-utc", required=True)
    p.add_argument("--window-end-utc", required=True)
    p.add_argument("--execute", action="store_true")
    p.add_argument(
        "--render-preview", action="store_true", help="Unity: use a real graphics device for diagnostic previews"
    )
    p.add_argument("--prefab-identity-baseline", help="Unity: preserve shared Prefab object IDs from a frozen native resource candidate")
    p.add_argument("--expected-prefab-identity-baseline", help="SHA-256 of the frozen Prefab identity baseline manifest")


@actions.handle("native-import")
def _native_import(args, *, usage_parser):
    from grea.recovery.editor.native import native_import

    result = native_import(
        args.candidate,
        args.out,
        args.editor_path,
        args.expected_manifest,
        args.budget_seconds,
        args.deadline_utc,
        args.window_end_utc,
        args.execute,
        render_preview=args.render_preview,
        prefab_identity_baseline=args.prefab_identity_baseline,
        expected_prefab_identity_baseline=args.expected_prefab_identity_baseline,
    )
    # The exit code states only whether the main product is complete: the plan, or the imported and checked project.
    # Work that remains after it is in followUps; failed checks of an incomplete import are in failures.
    summary = {k: result.get(k) for k in ("status", "processStarted", "processExited", "pid", "reason", "report")}
    summary.update(product=result["product"], followUps=result.get("followUps", []))
    if result.get("failures"):
        summary["failures"] = result["failures"]
    return summary, 0 if result["product"]["complete"] else 1


@actions.declare("recover-native-execution")
def _recover_native_execution_parameters(sub):
    p = sub.add_parser(
        "recover-native-execution",
        help="Write a hash-bound independent receipt for a stopped transaction without changing old evidence or launching an Editor",
    )
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.handle("recover-native-execution")
def _recover_native_execution(args, *, usage_parser):
    from grea.recovery.editor.native import recover_execution

    result = recover_execution(args.request, args.expected_request, args.out)
    return (result, 0)


@actions.declare("shard-unity-plan")
def _shard_unity_plan_parameters(sub):
    p = sub.add_parser("shard-unity-plan", help="Checkpoint all owned Unity plan inputs in verified chunks")
    p.add_argument("--plan", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--max-new-chunks", type=int)


@actions.handle("shard-unity-plan")
def _shard_unity_plan(args, *, usage_parser):
    from grea.recovery.pipeline.export_plan import shard

    result = shard(args.plan, args.out, args.expected_manifest, args.max_new_chunks)
    return (result, 1 if result["status"] == "paused" else 0)


@actions.declare("restore-unity-plan")
def _restore_unity_plan_parameters(sub):
    p = sub.add_parser("restore-unity-plan", help="Reassemble the exact owned plan stage from its pinned index")
    p.add_argument("--index", required=True)
    p.add_argument("--expected-index", required=True)
    p.add_argument("--out", required=True)


@actions.handle("restore-unity-plan")
def _restore_unity_plan(args, *, usage_parser):
    from grea.recovery.pipeline.export_plan import restore

    return (restore(args.index, args.expected_index, args.out), 0)


@actions.declare("assemble-unity-runtime")
def _assemble_runtime_parameters(sub):
    p = sub.add_parser("assemble-unity-runtime", help="Assemble a closed WASM replay into a frozen Unity project and verify original scene bindings in the Editor")
    p.add_argument("--request", required=True, help="Pinned project, replay, assembly roots and original script bindings")
    p.add_argument("--expected-request", required=True, help="SHA-256 of the reviewed assembly request")
    p.add_argument("--editor", required=True, help="Exact target Unity Editor executable")
    p.add_argument("--budget-seconds", type=int, default=1200)
    p.add_argument("--out", required=True, help="New independent export directory")


@actions.handle("assemble-unity-runtime")
def _assemble_runtime(args, *, usage_parser):
    from grea.features.project.runtime_assembly import assemble

    return (assemble(args.request, args.expected_request, args.editor, args.out, args.budget_seconds), 0)


@actions.declare("assemble-unity-sources")
def _assemble_sources_parameters(sub):
    p = sub.add_parser("assemble-unity-sources", help="Project every assembly of a closed WASM replay as sources into a converted Unity project at the original script slots; optionally import and compile it in the Editor")
    p.add_argument("--request", required=True, help="Pinned converted project, replay, scripts root, provider references and superseded roots")
    p.add_argument("--expected-request", required=True, help="SHA-256 of the reviewed source assembly request")
    p.add_argument("--editor", help="Exact target Unity Editor executable; imports a disposable copy and reports the compile result")
    p.add_argument("--budget-seconds", type=int, default=3600)
    p.add_argument("--out", required=True, help="New independent export directory")


@actions.handle("assemble-unity-sources")
def _assemble_sources(args, *, usage_parser):
    from grea.features.project.source_assembly import assemble_sources

    result = assemble_sources(args.request, args.expected_request, args.out, args.editor, args.budget_seconds)
    return (result, 0 if result['editor'] in ('not_run', 'compiled') else 1)


@actions.declare("forecast-unity-gaps")
def _forecast_gaps_parameters(sub):
    p = sub.add_parser("forecast-unity-gaps", help="List the recovery gaps an imported assemble-unity-sources project will reach (load, lifecycle, per-frame, focus) from its compiled IL")
    p.add_argument("--project", required=True, help="Assembled project already imported in Unity (Library/ScriptAssemblies present)")
    p.add_argument("--focus", help="Optional JSON [{label, type, method}] of business entry methods")
    p.add_argument("--out", required=True, help="New independent report directory")


@actions.handle("forecast-unity-gaps")
def _forecast_gaps(args, *, usage_parser):
    from grea.features.project.gap_forecast import forecast

    return (forecast(args.project, args.out, args.focus), 0)


@actions.declare("freeze-native-selection")
def _freeze_native_selection_parameters(sub):
    p = sub.add_parser(
        "freeze-native-selection",
        help="Freeze selected saved Unity Prefabs with native identities and producer-declared compile dependencies",
    )
    p.add_argument("--candidate", required=True)
    p.add_argument(
        "--prefab",
        action="append",
        required=True,
        help="Exact candidate-relative Assets Prefab path; repeat to select more than one",
    )
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--expected-readback", required=True)
    p.add_argument("--out", required=True)


@actions.handle("freeze-native-selection")
def _freeze_native_selection(args, *, usage_parser):
    from grea.recovery.editor.native_selection import freeze

    frozen = freeze(args.candidate, args.prefab, args.out, args.expected_manifest, args.expected_readback)
    return (
        dict(
            status="frozen",
            manifest=str(Path(args.out) / "manifest.json"),
            files=len(frozen["files"]),
            selection=frozen["selection"],
            diagnostics=frozen.get("diagnostics", []),
        ),
        0,
    )


@actions.declare("upgrade-native-runtime")
def _upgrade_native_runtime_parameters(sub):
    p = sub.add_parser(
        "upgrade-native-runtime",
        help="Copy a frozen selection and upgrade only exact known native presentation templates",
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--out", required=True)


@actions.handle("upgrade-native-runtime")
def _upgrade_native_runtime(args, *, usage_parser):
    from grea.recovery.editor.native_runtime_update import upgrade

    updated = upgrade(args.candidate, args.expected_manifest, args.out)
    return (
        dict(
            status="prepared",
            manifest=str(Path(args.out) / "manifest.json"),
            runtimeUpdate=updated["runtimeUpdate"],
        ),
        0,
    )


@actions.declare("register", route=None)
def _register_parameters(sub):
    p = sub.add_parser("register")
    p.add_argument("--candidate", required=True)
    p.add_argument("--out", required=True)


@actions.handle("register")
def _register(args, *, usage_parser):
    from grea.recovery.io import new_output, write_json, finish

    record = incremental.register(args.candidate, Path.cwd())
    out = new_output(args.out, [Path(args.candidate).resolve()])
    write_json(out / "registration.json", record)
    result = finish(out, dict(schemaVersion=1, diagnostics=[], registration=record))
    return (
        dict(
            status=result["status"],
            assets=result.get("counts", {}).get("assets", len(result.get("assets", []))),
            spriteFrames=result.get("counts", {}).get("spriteFrames", len(result.get("spriteFrames", []))),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


@actions.declare("apply", route=None)
def _apply_parameters(sub):
    p = sub.add_parser("apply")
    p.add_argument("--target", required=True)
    p.add_argument("--candidate", required=True)
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--write", action="store_true")
    p.add_argument("--preview")


@actions.handle("apply")
def _apply(args, *, usage_parser):
    result = incremental.apply(
        args.target, args.candidate, args.expected_manifest, args.out, Path.cwd(), args.write, args.preview
    )
    return (
        dict(
            status=result["status"],
            assets=result.get("counts", {}).get("assets", len(result.get("assets", []))),
            spriteFrames=result.get("counts", {}).get("spriteFrames", len(result.get("spriteFrames", []))),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


