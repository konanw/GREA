"""Prefab recovery command declarations and orchestration.

Algorithms and transaction guards remain in grea.recovery.
"""

import json
from grea.recovery.sources.compiled import fail

from grea.contracts.command import StageActions

actions = StageActions("recovery")


@actions.declare("compare-native-identities")
def _compare_native_identities_parameters(sub):
    p = sub.add_parser("compare-native-identities", help="Compare saved Prefab GUIDs and source-node Transform local IDs without adoption")
    p.add_argument("--fixed-assets", action="store_true",
                   help="Compare cold-read adopted fields, editable Prefab GUIDs and all serialized component/object IDs")
    for name in ("before", "expected-before", "after", "expected-after", "out"):
        p.add_argument("--" + name, required=True)


@actions.handle("compare-native-identities")
def _compare_native_identities(args, *, usage_parser):
    if args.fixed_assets:
        from grea.recovery.unity.unity_fixed_asset_identity import compare as compare_fields

        report = compare_fields(args.before, args.expected_before, args.after, args.expected_after, args.out)
        return report, 0 if report["status"] == "matched" else 1
    from grea.recovery.unity.unity_prefab_identity_compare import compare

    return (compare(args.before, args.expected_before, args.after, args.expected_after, args.out), 0)


@actions.declare("select-prefab-presentation", route="select-presentation")
def _select_prefab_presentation_parameters(sub):
    p = sub.add_parser("select-prefab-presentation", help="Freeze a representative Cocos UI Prefab sample")
    p.add_argument("--ir", required=True)
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--pool")
    p.add_argument("--exclude")
    p.add_argument("--out", required=True)


@actions.handle("select-prefab-presentation")
def _select_prefab_presentation(args, *, usage_parser):
    from grea.recovery.prefab.prefab_presentation_audit import select

    count = select(args.ir, args.limit, args.out, args.pool, args.exclude)
    return (dict(selected=count), 0)


@actions.declare("audit-prefab-presentation", route="audit-presentation")
def _audit_prefab_presentation_parameters(sub):
    p = sub.add_parser(
        "audit-prefab-presentation", help="Verify saved prefab references, sibling order and layout coordinates"
    )
    p.add_argument("--project", action="append", required=True)
    p.add_argument("--selection", required=True)
    p.add_argument("--out", required=True)


@actions.handle("audit-prefab-presentation")
def _audit_prefab_presentation(args, *, usage_parser):
    from grea.recovery.prefab.prefab_presentation_audit import audit

    report = audit(args.project, args.selection, args.out)
    return ({key: report[key] for key in ("selected", "structuralIssues")}, 1 if report["structuralIssues"] else 0)


@actions.declare("prepare-unity-runtime-hosts", route="prepare-hosts")
def _prepare_unity_runtime_hosts_parameters(sub):
    p = sub.add_parser(
        "prepare-unity-runtime-hosts", help="Identify original per-prefab MonoBehaviour hosts for native validation"
    )
    p.add_argument("--manifest", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--project", help="Install the matching Editor save/cold verifier in this candidate")


@actions.handle("prepare-unity-runtime-hosts")
def _prepare_unity_runtime_hosts(args, *, usage_parser):
    from grea.recovery.unity.unity_runtime_hosts import prepare as prepare_hosts

    return (prepare_hosts(args.manifest, args.out, args.project), 0)


@actions.declare("continue-static-prefabs")
def _continue_static_prefabs_parameters(sub):
    p = sub.add_parser(
        "continue-static-prefabs",
        help="Continue pinned component families in a fresh plan without rerunning source normalization",
    )
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.handle("continue-static-prefabs")
def _continue_static_prefabs(args, *, usage_parser):
    from grea.recovery.prefab.static.prefab_static_continuation import prepare

    result = prepare(args.request, args.expected_request, args.out)
    return (
        {k: result[k] for k in ("preparationStatus", "planPath", "familyResults", "native", "visual")},
        0 if result["preparationStatus"] == "prepared" else 1,
    )


@actions.declare("prefab-static-fields", route="static-fields")
def _prefab_static_fields_parameters(sub):
    p = sub.add_parser(
        "prefab-static-fields", help="Preserve serialized custom fields in a fresh IR stage without rerunning resources"
    )
    p.add_argument("--manifest", required=True)
    p.add_argument("--ir", required=True)
    p.add_argument("--out", required=True)


@actions.handle("prefab-static-fields")
def _prefab_static_fields(args, *, usage_parser):
    from grea.recovery.prefab.static.prefab_static_pipeline import project_ir

    result = project_ir(args.manifest, args.ir, args.out)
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


@actions.declare("recover-unity-prefabs", route="recover")
def _recover_unity_prefabs_parameters(sub):
    p = sub.add_parser(
        "recover-unity-prefabs",
        help="Recover selected Unity-source Prefabs from exact reader/provider caches and structural type evidence",
    )
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)
    p.add_argument(
        "--input-path-map", help="Explicit input-root relocation descriptor; original input hashes remain mandatory"
    )
    p.add_argument("--expected-input-path-map", help="SHA256 of the explicit relocation descriptor")


@actions.handle("recover-unity-prefabs")
def _recover_unity_prefabs(args, *, usage_parser):
    from grea.recovery.prefab.unity.unity_prefab_recovery import recover
    from grea.recovery.input_relocation import command_context

    with command_context(args):
        result = recover(args.request, args.expected_request, args.out)
    return (
        dict(status=result["status"], report=str(args.out) + "/result.json", native=result["native"]),
        1 if result["status"] == "needs_action" else 0,
    )


@actions.declare("inspect-unity-prefab-schemas", route="inspect-schemas")
def _inspect_unity_prefab_schemas_parameters(sub):
    p = sub.add_parser(
        "inspect-unity-prefab-schemas",
        help="Read exact built-in schemas from a pinned source bundle without executing game code",
    )
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.handle("inspect-unity-prefab-schemas")
def _inspect_unity_prefab_schemas(args, *, usage_parser):
    from grea.recovery.prefab.unity.unity_prefab_recovery import pinned
    from grea.recovery.prefab.unity.unity_prefab_schemas import extract_builtin_schemas

    _, raw = pinned(dict(path=args.request, sha256=args.expected_request), 8 * 1024 * 1024)
    request = json.loads(raw)
    if (
        request.get("contract") != "grea-recovery-unity-prefab-builtin-schema-request/1"
        or request.get("schemaVersion") != 1
    ):
        fail("UNITY_PREFAB_BUILTIN_SCHEMA_REQUEST", args.request, "Versioned built-in schema request required")
    result = extract_builtin_schemas(
        request["source"]["path"],
        request["source"]["sha256"],
        request["providerPython"],
        request["wantedObjects"],
        args.out,
        budget_seconds=request.get("budgetSeconds", 120),
        prior_reader_evidence=request.get("priorReaderEvidence"),
    )
    return (
        dict(
            status=result["status"], report=str(args.out) + "/receipt.json", processExited=result["processExited"]
        ),
        0 if result["status"] == "schemas_read" else 1,
    )


@actions.declare("rebuild-unity-prefab-texture-material-assets", route="rebuild-texture-materials")
def _rebuild_unity_prefab_texture_material_assets_parameters(sub):
    p = sub.add_parser(
        "rebuild-unity-prefab-texture-material-assets",
        help="Rebind selected original texture pixels into before-pinned native Materials; Shader semantics remain unverified",
    )
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--unity-editor", required=True)
    p.add_argument("--budget-seconds", type=int, default=600)
    p.add_argument("--out", required=True)


@actions.handle("rebuild-unity-prefab-texture-material-assets")
def _rebuild_unity_prefab_texture_material_assets(args, *, usage_parser):
    from grea.recovery.prefab.unity.unity_prefab_texture_material_rebuild import execute

    result = execute(args.request, args.expected_request, args.out, args.unity_editor, args.budget_seconds)
    return (result, 0)


@actions.declare("rebuild-unity-prefab-assets", route="rebuild-assets")
def _rebuild_unity_prefab_assets_parameters(sub):
    p = sub.add_parser(
        "rebuild-unity-prefab-assets",
        help="Create and independently reopen explicitly selected source-derived native Sprite assets",
    )
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--unity-editor", required=True)
    p.add_argument("--budget-seconds", type=int, default=600)
    p.add_argument("--out", required=True)


@actions.handle("rebuild-unity-prefab-assets")
def _rebuild_unity_prefab_assets(args, *, usage_parser):
    from grea.recovery.prefab.unity.unity_prefab_asset_rebuild import execute

    result = execute(args.request, args.expected_request, args.out, args.unity_editor, args.budget_seconds)
    return (result, 0)


@actions.declare("verify-unity-prefabs", route="verify")
def _verify_unity_prefabs_parameters(sub):
    p = sub.add_parser(
        "verify-unity-prefabs", help="Verify a selected Unity-source candidate in a fresh owned native Editor project"
    )
    p.add_argument(
        "--headless", action="store_true", help="Use no graphics or Editor window; visible presentation remains not_run"
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--unity-editor", required=True)
    p.add_argument("--budget-seconds", type=int, default=600)
    p.add_argument("--out", required=True)
    p.add_argument(
        "--input-path-map", help="Explicit input-root relocation descriptor; original input hashes remain mandatory"
    )
    p.add_argument("--expected-input-path-map", help="SHA256 of the explicit relocation descriptor")


@actions.handle("verify-unity-prefabs")
def _verify_unity_prefabs(args, *, usage_parser):
    from grea.recovery.prefab.unity.unity_prefab_native import execute
    from grea.recovery.input_relocation import command_context

    with command_context(args):
        result = execute(
            args.candidate,
            args.expected_manifest,
            args.out,
            args.unity_editor,
            args.budget_seconds,
            headless=args.headless,
        )
    return (
        {k: v for k, v in result.items() if k != "savedFiles"},
        0 if result["status"] == "native-verified-subset" else 1,
    )


@actions.declare("freeze-unity-prefabs", route="freeze")
def _freeze_unity_prefabs_parameters(sub):
    p = sub.add_parser("freeze-unity-prefabs", help="Freeze exact independently reopened Unity-source candidate bytes")
    p.add_argument("--native-output", required=True)
    p.add_argument("--expected-execution", required=True)
    p.add_argument("--out", required=True)
    p.add_argument(
        "--input-path-map", help="Explicit input-root relocation descriptor; original input hashes remain mandatory"
    )
    p.add_argument("--expected-input-path-map", help="SHA256 of the explicit relocation descriptor")


@actions.handle("freeze-unity-prefabs")
def _freeze_unity_prefabs(args, *, usage_parser):
    from grea.recovery.prefab.unity.unity_prefab_native import freeze
    from grea.recovery.input_relocation import command_context

    with command_context(args):
        result = freeze(args.native_output, args.expected_execution, args.out)
    return (result, 1 if result["status"] == "needs_action" else 0)



@actions.declare("link-runtime-references", route="link-runtime-references")
def _link_runtime_references_parameters(sub):
    p = sub.add_parser("link-runtime-references",
                       help="Fill empty business references to runtime-bound components (Spine, Animation, label renderers) in saved prefabs")
    p.add_argument("--project", required=True, help="Unity project exported by GREA (keeps Assets/Game/Editor/Conversion)")
    p.add_argument("--plan", required=True, help="The export plan.json the project was imported from")
    p.add_argument("--editor", required=True, help="Unity Editor executable")
    p.add_argument("--out", required=True, help="New directory for the request, receipt and Unity log")
    p.add_argument("--dry-run", action="store_true", help="Report the links without saving prefabs")


@actions.handle("link-runtime-references")
def _link_runtime_references(args, *, usage_parser):
    from grea.recovery.unity.runtime_component_references import link

    result = link(args.project, args.plan, args.editor, args.out, dry_run=args.dry_run)
    return (result, 0 if result["status"] == "ok" else 1)


@actions.declare("apply-layout-scale", route="apply-layout-scale")
def _apply_layout_scale_parameters(sub):
    p = sub.add_parser("apply-layout-scale",
                       help="Turn on scale-aware sizing for saved linear layouts whose source set affectedByScale (older plans dropped it)")
    p.add_argument("--project", required=True, help="Unity project exported by GREA (keeps Assets/Game/Editor/Conversion)")
    p.add_argument("--plan", required=True, help="The export plan.json the project was imported from")
    p.add_argument("--editor", required=True, help="Unity Editor executable")
    p.add_argument("--out", required=True, help="New directory for the request, receipt and Unity log")
    p.add_argument("--dry-run", action="store_true", help="Report the layouts without saving prefabs")


@actions.handle("apply-layout-scale")
def _apply_layout_scale(args, *, usage_parser):
    from grea.recovery.unity.runtime_component_references import link

    result = link(args.project, args.plan, args.editor, args.out, dry_run=args.dry_run, pass_="layout-scale")
    return (result, 0 if result["status"] == "ok" else 1)

ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


