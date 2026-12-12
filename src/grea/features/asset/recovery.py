"""Asset recovery command declarations and orchestration.

Algorithms and transaction guards remain in grea.recovery.
"""

import zipfile
from grea.recovery.sources.compiled import fail
from pathlib import Path
from grea.recovery.unity.unity_visual_repair import add_arguments as visual_arguments
from grea.recovery import __file__ as recovery_package_file

from grea.providers import provider_path
from grea.contracts.command import StageActions

actions = StageActions("recovery")


@actions.declare("prepare-sprite-geometry-repair")
def _prepare_sprite_geometry_parameters(sub):
    p = sub.add_parser("prepare-sprite-geometry-repair", help="Prepare source-proven logical/trim geometry repair for pinned adopted Sprites; no Editor or project write")
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.handle("prepare-sprite-geometry-repair")
def _prepare_sprite_geometry(args, *, usage_parser):
    from grea.recovery.unity.unity_sprite_geometry_repair import prepare
    return prepare(args.request, args.expected_request, args.out), 0


@actions.declare("resource-probe")
def _resource_probe_parameters(sub):
    p = sub.add_parser(
        "resource-probe", help="Prepare a minimal native resource probe from exact frozen candidate closures"
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--expected-manifest", required=True)
    resource = p.add_mutually_exclusive_group(required=True)
    resource.add_argument("--spine", action="append")
    resource.add_argument("--shader")
    p.add_argument("--out", required=True)


@actions.handle("resource-probe")
def _resource_probe(args, *, usage_parser):
    from grea.recovery.editor.resource_probe import prepare, prepare_shader

    result = (
        prepare_shader(args.candidate, args.expected_manifest, args.shader, args.out)
        if args.shader
        else prepare(args.candidate, args.expected_manifest, args.spine, args.out)
    )
    return (result, 0)


@actions.declare("audit-spine-attachments")
def _audit_spine_arguments(sub):
    parser = sub.add_parser("audit-spine-attachments",
                            help="Check pinned Spine 3.8 binary attachments against exported atlas text.")
    for option in ("candidate", "expected-manifest", "runtime", "expected-runtime", "out"):
        parser.add_argument("--" + option, required=True)
    parser.add_argument("--source-id", action="append", default=[])


@actions.handle("audit-spine-attachments")
def _audit_spine(args, *, usage_parser):
    from grea.recovery.spine_audit import audit

    result = audit(args.candidate, args.expected_manifest, args.runtime, args.expected_runtime,
                   args.out, source_ids=args.source_id)
    return result, int(result["status"] == "partial")


@actions.declare("acquire-resources")
def _acquire_resources_parameters(sub):
    p = sub.add_parser(
        "acquire-resources",
        help="Fetch only an explicit resource list; verified partial receipts can be resumed into a fresh layer",
    )
    p.add_argument("--manifest", required=True)
    p.add_argument("--input-set", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--cache-root")
    p.add_argument("--resume-from")
    p.add_argument("--offline", action="store_true")
    p.add_argument("--budget-seconds", type=int, default=900)
    p.add_argument("--max-attempts", type=int, default=3)


@actions.handle("acquire-resources")
def _acquire_resources(args, *, usage_parser):
    from grea.recovery.pipeline.acquisition import prepare, acquire
    from grea.recovery.inputs import input_set

    settings = prepare(
        args.manifest,
        args.out,
        input_set(args.input_set),
        args.cache_root,
        args.budget_seconds,
        resume_from=args.resume_from,
        max_attempts=args.max_attempts,
    )
    result = acquire(settings, args.offline)
    return (
        dict(
            status="complete" if result["summary"]["allDeclaredAvailable"] else "partial",
            report=str(result["receipt"]),
            inputSet=str(result["inputSet"]),
            summary=result["summary"],
        ),
        0 if result["summary"]["allDeclaredAvailable"] else 1,
    )


@actions.declare("inspect-aliases")
def _inspect_aliases_parameters(sub):
    p = sub.add_parser("inspect-aliases", help="Inspect exact frozen evidence; no source program execution")
    p.add_argument("--source", required=True)
    p.add_argument("--member", help="Exact ZIP member; expected SHA identifies member bytes, not the outer ZIP")
    p.add_argument("--expected-sha", required=True)
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--out", required=True)
    p.add_argument("--alias")
    p.add_argument("--content-source")
    p.add_argument("--content-prefix", default="")


@actions.handle("inspect-aliases")
def _inspect_aliases(args, *, usage_parser):
    from grea.recovery.evidence.evidence_queries import inspect_aliases

    try:
        result = inspect_aliases(
            args.source,
            args.expected_sha,
            args.out,
            member=args.member,
            alias=args.alias,
            limit=args.limit,
            content_source=args.content_source,
            content_prefix=args.content_prefix,
        )
    except (zipfile.BadZipFile, EOFError) as error:
        fail("EVIDENCE_ARCHIVE", args.source or args.manifest, str(error))
    return (
        dict(status=result["status"], operation=result["operation"], report=str(args.out) + "/inspection.json"),
        0,
    )


@actions.declare("acquire-unity-textures")
def _acquire_unity_textures_parameters(sub):
    p = sub.add_parser(
        "acquire-unity-textures", help="Capture exact serialized ASTC keys under a literal original DATA_CDN"
    )
    for name in ("inspection", "cache-manifest", "cdn-source", "cdn-root", "out"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--cache-root")
    p.add_argument("--budget-seconds", type=int, default=1200)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--resume", action="store_true")


@actions.handle("acquire-unity-textures")
def _acquire_unity_textures(args, *, usage_parser):
    from grea.recovery.unity.unity_texture_acquisition import acquire

    result = acquire(
        args.inspection,
        args.cache_manifest,
        args.cdn_source,
        args.cdn_root,
        args.out,
        args.cache_root,
        args.budget_seconds,
        args.workers,
        args.resume,
    )
    return (result, 0 if result["status"] == "captured" else 1)


@actions.declare("repair-unity-visuals")
def _repair_unity_visuals_parameters(sub):
    visual_arguments(
        sub.add_parser(
            "repair-unity-visuals", help="Prepare source-identified UI and effect repairs for an exported Unity project"
        )
    )


@actions.handle("repair-unity-visuals")
def _repair_unity_visuals(args, *, usage_parser):
    from grea.recovery.unity.unity_visual_repair import run as repair_visuals

    return (repair_visuals(args), 0)


@actions.declare("export-unity-textures")
def _export_unity_textures_parameters(sub):
    p = sub.add_parser(
        "export-unity-textures",
        help="Export exact selected hydrated Texture2D pixels as PNG candidates without whole-container AssetRipper export",
    )
    for name in (
        "source",
        "derivative",
        "hydration-report",
        "expected-hydration-sha256",
        "selection-manifest",
        "out",
    ):
        p.add_argument("--" + name, required=True)
    p.add_argument("--provider-python", help="Override the managed UnityPy interpreter")
    p.add_argument("--budget-seconds", type=int, default=120)


@actions.handle("export-unity-textures")
def _export_unity_textures(args, *, usage_parser):
    from grea.recovery.unity.unity_texture_export import export as export_textures

    result = export_textures(
        args.source,
        args.derivative,
        args.hydration_report,
        args.expected_hydration_sha256,
        args.selection_manifest,
        provider_path("unitypy", args.provider_python),
        args.out,
        args.budget_seconds,
    )
    return (result, 0 if result["status"] == "exported" else 1)


@actions.declare("classify-unity-shaders")
def _classify_unity_shaders_parameters(sub):
    p = sub.add_parser(
        "classify-unity-shaders",
        help="Classify frozen recovered Shader evidence without compiling, moving or re-exporting assets",
    )
    for name in ("project", "manifest", "expected-manifest", "out"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--source-mapping")
    p.add_argument("--expected-source-mapping")


@actions.handle("classify-unity-shaders")
def _classify_unity_shaders(args, *, usage_parser):
    from grea.recovery.shader.shader_handoff import classify_project

    result = classify_project(
        args.project,
        args.manifest,
        args.expected_manifest,
        args.out,
        args.source_mapping,
        args.expected_source_mapping,
    )
    return (result, 0)


@actions.declare("freeze-resource-candidate")
def _freeze_resource_candidate_parameters(sub):
    p = sub.add_parser(
        "freeze-resource-candidate",
        help="Seal saved resource inventory and retain current verification gaps; does not grant accepted selection; no Editor launch",
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--expected-readback", required=True)
    p.add_argument("--expected-source-readback")
    p.add_argument("--out", required=True)


@actions.handle("freeze-resource-candidate")
def _freeze_resource_candidate(args, *, usage_parser):
    from grea.recovery.pipeline.package_modules import freeze_native_resources

    result = freeze_native_resources(
        args.candidate, args.expected_manifest, args.expected_readback, args.out,
        expected_source_readback_sha256=args.expected_source_readback,
    )
    return (result, 1 if result["workflowStatus"] == "partial" else 0)


@actions.declare("refresh-static-spine-helpers")
def _refresh_static_spine_helpers_parameters(sub):
    p = sub.add_parser(
        "refresh-static-spine-helpers",
        help="Refresh pinned native helpers and Atlas mapping in a fresh stage while reusing decoded texture bytes",
    )
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.handle("refresh-static-spine-helpers")
def _refresh_static_spine_helpers(args, *, usage_parser):
    from grea.recovery.prefab.static.prefab_static_spine_refresh import prepare

    result = prepare(args.request, args.expected_request, args.out)
    return (
        {k: result[k] for k in ("preparationStatus", "planPath", "native", "visual")},
        0 if result["preparationStatus"] == "prepared" else 1,
    )


@actions.declare("complete-static-spine-defaults")
def _complete_static_spine_defaults_parameters(sub):
    p = sub.add_parser(
        "complete-static-spine-defaults",
        help="Apply pinned source-version defaults and reuse decoded Spine pages in a fresh stage",
    )
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.handle("complete-static-spine-defaults")
def _complete_static_spine_defaults(args, *, usage_parser):
    from grea.recovery.prefab.static.prefab_static_spine_defaults import prepare

    result = prepare(args.request, args.expected_request, args.out)
    return (
        {k: result[k] for k in ("status", "planPath", "rendering", "native", "visual")},
        0 if result["status"] == "prepared" else 1,
    )


@actions.declare("prepare-button-material-retry")
def _prepare_button_material_retry_parameters(sub):
    p = sub.add_parser(
        "prepare-button-material-retry",
        help="Prepare a pinned Unity adapter for source-backed tiled Button target Images",
    )
    for flag in ("candidate", "expected-manifest", "plan", "ir", "out"):
        p.add_argument("--" + flag, required=True)


@actions.handle("prepare-button-material-retry")
def _prepare_button_material_retry(args, *, usage_parser):
    from grea.recovery.prefab.button_material_retry import prepare

    return (prepare(args.candidate, args.expected_manifest, args.plan, args.ir, args.out), 0)


@actions.declare("prepare-source-system-fonts")
def _prepare_source_system_fonts_parameters(sub):
    p = sub.add_parser(
        "prepare-source-system-fonts",
        help="Resolve pinned source system Labels using existing CoreText and Unity font contracts",
    )
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.handle("prepare-source-system-fonts")
def _prepare_source_system_fonts(args, *, usage_parser):
    from grea.recovery.cocos.source_system_font_preparation import prepare

    prepared = prepare(args.request, args.expected_request, args.out)
    return (prepared.record, 0 if prepared.status == "prepared" else 1)


@actions.declare("generate-source-system-fonts")
def _generate_source_system_fonts_parameters(sub):
    p = sub.add_parser(
        "generate-source-system-fonts",
        help="Generate and validate static glyph inputs from a pinned source font preparation",
    )
    p.add_argument("--preparation", required=True)
    p.add_argument("--expected-preparation", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--budget-seconds", type=int, default=240)


@actions.handle("generate-source-system-fonts")
def _generate_source_system_fonts(args, *, usage_parser):
    from grea.recovery.cocos.source_system_font_preparation import generate

    generated = generate(args.preparation, args.expected_preparation, args.out, budget_seconds=args.budget_seconds)
    return (generated.record, 0 if generated.status == "prepared" else 1)


@actions.declare("complete-native-font")
def _complete_native_font_parameters(sub):
    p = sub.add_parser(
        "complete-native-font",
        help="Append an explicitly pinned consumer text corpus using the same static font face and preserved glyphs",
    )
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.handle("complete-native-font")
def _complete_native_font(args, *, usage_parser):
    from grea.recovery.io import read, load, sha
    from grea.recovery.editor.native_font_completion import complete_native_font_from_corpus, NativeFontCompletionError

    raw_request = read(args.request)
    if sha(raw_request) != args.expected_request:
        fail("FONT_REQUEST_SHA_MISMATCH", args.request, "Consumer font request differs from its pin")
    request = load(raw_request)
    allowed = {
        "corpus_path",
        "expected_corpus_sha256",
        "base_binding_path",
        "expected_base_binding_sha256",
        "base_generation_receipt_path",
        "expected_base_generation_receipt_sha256",
        "base_static_plan_path",
        "expected_base_static_plan_sha256",
        "static_font_asset_id",
        "requested_primary_family",
        "expected_primary_style",
        "watch_files",
    }
    required = allowed - {"requested_primary_family", "expected_primary_style", "watch_files"}
    if not isinstance(request, dict) or set(request) - allowed or required - set(request):
        fail("FONT_REQUEST_INVALID", args.request, "Expected the documented pinned consumer font request fields")
    try:
        result = complete_native_font_from_corpus(
            **request,
            generator_path=Path(recovery_package_file).parent / "targets" / "GenerateCoreTextSdf.swift",
            output_dir=args.out,
        )
    except NativeFontCompletionError as exc:
        fail("FONT_COMPLETION_REJECTED", args.request, str(exc))
    return (result, 0)


@actions.declare("stage-native-font")
def _stage_native_font_parameters(sub):
    p = sub.add_parser(
        "stage-native-font", help="Prepare a separate native Unity project to apply a pinned static-font completion"
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--completion", required=True)
    p.add_argument("--expected-completion", required=True)
    p.add_argument("--out", required=True)


@actions.handle("stage-native-font", "finish-native-font")
def _stage_native_font(args, *, usage_parser):
    from grea.recovery.editor.native_font_stage import stage, finish_stage, NativeFontStageError

    try:
        if args.command == "stage-native-font":
            result = stage(
                args.candidate, args.expected_manifest, args.completion, args.expected_completion, args.out
            )
        else:
            result = finish_stage(
                args.project, args.expected_stage_manifest, args.readback, args.expected_readback, args.out
            )
    except NativeFontStageError as exc:
        fail("NATIVE_FONT_STAGE_REJECTED", args.out, str(exc))
    return (result, 0)


@actions.declare("finish-native-font")
def _finish_native_font_parameters(sub):
    p = sub.add_parser(
        "finish-native-font", help="Freeze the actually saved font candidate after native identity and glyph checks"
    )
    p.add_argument("--project", required=True)
    p.add_argument("--expected-stage-manifest", required=True)
    p.add_argument("--readback", required=True)
    p.add_argument("--expected-readback", required=True)
    p.add_argument("--out", required=True)


@actions.declare("prepare-font-atlas-compaction")
def _prepare_font_atlas_compaction_parameters(sub):
    p = sub.add_parser("prepare-font-atlas-compaction", help="Stage a lossless static font atlas crop in a new Unity candidate")
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.declare("finish-font-atlas-compaction")
def _finish_font_atlas_compaction_parameters(sub):
    p = sub.add_parser("finish-font-atlas-compaction", help="Freeze a font crop only after independent native reopen and exact pixel checks")
    p.add_argument("--stage", required=True)
    p.add_argument("--expected-stage", required=True)
    p.add_argument("--readback", required=True)
    p.add_argument("--expected-readback", required=True)
    p.add_argument("--out", required=True)


@actions.handle("prepare-font-atlas-compaction", "finish-font-atlas-compaction")
def _font_atlas_compaction(args, *, usage_parser):
    from grea.recovery.editor.native_font_compaction import prepare, finish, FontAtlasCompactionError

    try:
        if args.command == "prepare-font-atlas-compaction":
            result = prepare(args.request, args.expected_request, args.out)
        else:
            result = finish(args.stage, args.expected_stage, args.readback, args.expected_readback, args.out)
    except FontAtlasCompactionError as exc:
        fail("FONT_ATLAS_COMPACTION_REJECTED", args.out, str(exc))
    return (result, 0)


@actions.declare("prepare-unity-startup-loader")
def _startup_loader_parameters(sub):
    p = sub.add_parser("prepare-unity-startup-loader", help="Bind source version, dependency and preload indexes to a callable Unity Player loader")
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.handle("prepare-unity-startup-loader")
def _startup_loader(args, *, usage_parser):
    from grea.recovery.unity.unity_startup_loader import prepare

    return prepare(args.request, args.expected_request, args.out), 0


@actions.declare("prepare-unity-resource-replay")
def _resource_replay_parameters(sub):
    p = sub.add_parser("prepare-unity-resource-replay", help="Freeze versioned bundles, source members and external call sites for a Unity Player")
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--provider-python", help="Interpreter containing the pinned UnityPy provider")


@actions.handle("prepare-unity-resource-replay")
def _prepare_resource_replay(args, *, usage_parser):
    from grea.recovery.unity.unity_resource_replay import prepare
    return prepare(args.request, args.expected_request, args.out, provider_path("unitypy", args.provider_python)), 0


@actions.declare("prepare-unity-text-carriers")
def _text_carrier_parameters(sub):
    p = sub.add_parser("prepare-unity-text-carriers", help="Export original text members and a build plan so a target Editor can rebuild their carriers")
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--provider-python", help="Interpreter containing the pinned UnityPy provider")


@actions.handle("prepare-unity-text-carriers")
def _prepare_text_carriers(args, *, usage_parser):
    from grea.recovery.unity.unity_text_carriers import prepare
    return prepare(args.request, args.expected_request, args.out, provider_path("unitypy", args.provider_python)), 0


@actions.declare("prepare-unity-asset-carriers")
def _asset_carrier_parameters(sub):
    p = sub.add_parser("prepare-unity-asset-carriers", help="Stage recovered project assets and a build plan so a target Editor can rebuild the carriers of original resource keys")
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--out", required=True)


@actions.handle("prepare-unity-asset-carriers")
def _prepare_asset_carriers(args, *, usage_parser):
    from grea.recovery.unity.unity_asset_carriers import prepare
    return prepare(args.request, args.expected_request, args.out), 0


@actions.declare("verify-unity-resource-replay")
def _resource_trace_parameters(sub):
    p = sub.add_parser("verify-unity-resource-replay", help="Verify complete ordered Player reads and report the first resource failure")
    p.add_argument("--catalog", required=True)
    p.add_argument("--expected-catalog", required=True)
    p.add_argument("--trace", action="append", required=True, help="One complete Player JSONL per cold run")
    p.add_argument("--out", required=True)


@actions.handle("verify-unity-resource-replay")
def _verify_resource_replay(args, *, usage_parser):
    from grea.recovery.unity.unity_resource_trace import verify
    result = verify(args.catalog, args.expected_catalog, args.trace, args.out)
    return result, 0 if result["status"] == "verified" else 1


@actions.declare("recover-unity-editable-consumers")
def _editable_consumer_parameters(sub):
    p = sub.add_parser("recover-unity-editable-consumers", help="Restore source-bound atlas, font, Spine and table consumers in an independent Unity candidate")
    p.add_argument("--request", required=True)
    p.add_argument("--expected-request", required=True)
    p.add_argument("--unity-editor", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--budget-seconds", type=int, default=600)


@actions.handle("recover-unity-editable-consumers")
def _recover_editable_consumers(args, *, usage_parser):
    from .editable_consumers import recover
    try:
        return recover(args.request, args.expected_request, args.unity_editor, args.out, args.budget_seconds), 0
    except (ValueError, KeyError, TypeError, OSError) as exc:
        fail("UNITY_EDITABLE_CONSUMERS", args.out, str(exc))


@actions.declare("index-native-sprite-keys")
def _native_sprite_keys_parameters(sub):
    p = sub.add_parser("index-native-sprite-keys", help="Resolve published Creator SpriteFrame keys through bundle redirects to adopted native sprite paths")
    p.add_argument("--assets", required=True, help="GREA package cocos-assets.json")
    p.add_argument("--sprites", required=True, help="Adopted native sprite records with sourceId, identity and path")
    p.add_argument("--out", required=True)


@actions.handle("index-native-sprite-keys")
def _native_sprite_keys(args, *, usage_parser):
    from grea.recovery.assets.creator_sprite_keys import export
    result = export(args.assets, args.sprites, args.out)
    return result, 1 if result["pending"] else 0


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch
