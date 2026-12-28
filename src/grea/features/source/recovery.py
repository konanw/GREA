"""Source recovery command declarations and orchestration.

Algorithms and transaction guards remain in grea.recovery.
"""

from grea.recovery.sources.bundle import inspect, PROFILE
from grea.recovery.sources.project import inspect as inspect_project, catalog, PROFILE as PROJECT_PROFILE
from grea.recovery.normalize import normalize
from grea.recovery.targets.unity import plan, verify, handoff, PROFILE as UNITY_PROFILE
from grea.recovery.pipeline import incremental
from grea.recovery.sources.unity_worker import PROVIDER_VERSION as UNITYPY_VERSION
from pathlib import Path

from grea.providers import provider_path, unity_editor
from grea.contracts.command import StageActions, command_help
from grea.contracts.project_layout import VERSION as LAYOUT_VERSION
from grea.kernel.legacy_names import DEFAULT_NAMESPACE

from . import conversion_outcome as outcome

# A Unity-source import with --native ends in one of these when every check passed.
UNITY_SOURCE_IMPORTED = ("resource_subset_verified", "serialized_fields_verified")

actions = StageActions("recovery")


def _source_profile(value):
    from grea.recovery.sources.creator_versions import BUNDLE

    if value in (PROJECT_PROFILE, "cocos-2.1.2-resource", "generic-image-resources-v1", "egret-custom-resource-plist-v1") or BUNDLE.fullmatch(value):
        return value
    raise ValueError("Expected a Creator 2.x/3.x source profile or a supported resource profile")


def _sprite_frames(result):
    """Counted by the operation, listed by it, or found among the assets by their type."""
    listed = result.get("spriteFrames") or [row for row in result.get("assets") or [] if isinstance(row, dict) and row.get("kind") == "cc.SpriteFrame"]
    return (result.get("counts") or {}).get("spriteFrames", len(listed))


@actions.declare("plan-conversion-batches")
def _plan_conversion_batches_parameters(sub):
    p = sub.add_parser("plan-conversion-batches", help="Partition a pinned Unity bundle graph into bounded conversion batches")
    p.add_argument("--manifest", required=True, help="Pinned Unity bundle conversion-plan request JSON")
    p.add_argument("--expected-manifest", required=True, help="Exact SHA-256 of the conversion-plan request")
    p.add_argument("--output", required=True, help="Fresh directory for the conversion batch plan and supporting receipts")


@actions.handle("plan-conversion-batches")
def _plan_conversion_batches(args, *, usage_parser):
    from grea.recovery.unity.conversion_batches import plan

    return plan(args.manifest, args.expected_manifest, args.output), 0


@actions.declare("run-conversion-batches")
def _run_conversion_batches_parameters(sub):
    p = sub.add_parser("run-conversion-batches", help="Prepare texture caches and run or resume ordered offline Unity conversions")
    p.add_argument("--manifest", required=True, help="Pinned Unity conversion-run request JSON")
    p.add_argument("--expected-manifest", required=True, help="Exact SHA-256 of the conversion-run request")
    p.add_argument("--output", required=True, help="Fresh directory for texture preparation, batch results and the run receipt")
    p.add_argument("--provider-python", help="Override the managed UnityPy interpreter used by the batches")
    p.add_argument("--asset-ripper", help="Explicit AssetRipper executable for the conversion batches")
    p.add_argument("--prepare-only", action="store_true", help="Prepare texture inputs without converting batches")
    p.add_argument("--resume", help="Prior run manifest with terminal batch records")
    p.add_argument("--expected-resume", help="Exact SHA-256 of the prior run manifest")
    command_help(p, conditions=("Use --resume and --expected-resume together for a prior run with verified terminal records.",),
                 effects=("Writes an isolated batch workspace. Can launch UnityPy and AssetRipper for offline conversions.",))


@actions.handle("run-conversion-batches")
def _run_conversion_batches(args, *, usage_parser):
    from grea.recovery.unity.conversion_batches import run

    result = run(args.manifest, args.expected_manifest, args.output, provider_python=args.provider_python,
                 asset_ripper=args.asset_ripper, resume=args.resume, expected_resume=args.expected_resume,
                 prepare_only=args.prepare_only, resolve_python=lambda x: provider_path("unitypy", x))
    return result, int(result["status"] == "partial")


@actions.declare("convert")
def _convert_parameters(sub):
    p = sub.add_parser(
        "convert",
        description="Convert local sources into an isolated project candidate. Expanded inputs default to 2048 MiB per batch and 128 MiB per package entry. An explicit input set can set its combined budget.",
        help="Convert a source project into an isolated native project candidate",
    )
    p.add_argument(
        "--unity-system-fonts",
        choices=["coretext"],
        help="Resolve Cocos 2.4.15 system Labels on this Mac and generate required Unity SDF faces",
    )
    p.add_argument(
        "--native-unity-controls",
        action="store_true",
        help="Plan Creator 3.x controls and script subclasses of built-in components as native uGUI/TMP components "
        "with persistent calls (native code route evaluation; the source runtime also handles input)",
    )
    p.add_argument("--source", help="Local Unity container, wxapkg/APK, resource/project directory, project.json or bundle config.json")
    p.add_argument(
        "--format",
        choices=["none", "grea"],
        default=None,
        help=f"Deprecated since outputs already use {LAYOUT_VERSION}. The grea alias is accepted for fresh package/Unity conversion.",
    )
    p.add_argument(
        "--layout",
        help=f"Layout JSON with module, rename and bundle-role overrides for {LAYOUT_VERSION} paths",
    )
    p.add_argument(
        "--source-family",
        choices=["auto", "cocos", "unity", "laya", "layaair", "egret", "eraget", "custom", "other"],
        default="auto",
        help="Choose the source adapter explicitly or detect supported Unity headers and resource input profiles (auto)",
    )
    p.add_argument("--provider-python", help="Override the managed UnityPy interpreter for Unity sources")
    p.add_argument("--asset-ripper", help="Override the managed AssetRipper 2.0.0 executable")
    p.add_argument("--unity-editable-shaders", action="store_true",
                   help="Rebuild exact GLES shaders and typed material curves in the managed UnityPy environment")
    p.add_argument("--provider-budget-seconds", type=int, default=600, help="Unity export provider budget, 30..7200 seconds")
    p.add_argument(
        "--unity-object-value-limit",
        type=int,
        help="Unity inline value limit per object; default 250000, maximum 1000000; streamed payloads have separate byte limits",
    )
    p.add_argument(
        "--unity-container-value-limit",
        type=int,
        help="Unity inline value limit per input container; default 8000000, maximum 16000000",
    )
    p.add_argument(
        "--unity-texture-cache",
        help="Explicit local ASTC or single-level DDS/DXT5 cache pool for supported Unity texture-key hydration",
    )
    p.add_argument(
        "--unity-quarantine-invalid-textures",
        action="store_true",
        help="Explicit partial export excluding exact invalid ETC1 objects; originals and unresolved references retained",
    )
    p.add_argument(
        "--unity-dependency-manifest",
        help="Frozen Unity bundle lookup pool; export only exact reachable serialized-file closure",
    )
    p.add_argument(
        "--unity-export-scope",
        choices=["reachable", "all"],
        default="reachable",
        help="all exports every unique container in the explicit Unity bundle manifest",
    )
    p.add_argument("--unity-prepared-textures", help="Frozen prepare-unity-bulk output; reuse exact derived containers")
    p.add_argument(
        "--unity-reuse-provider-export", help="Frozen export-unity-bulk output; assemble without relaunching provider"
    )
    p.add_argument(
        "--unity-reuse-inspection", help="Reuse an exact same-worker complete inspect-unity --bundle-manifest snapshot"
    )
    p.add_argument(
        "--unity-code-evidence",
        help="Frozen metadata/declaration/source-code evidence manifest for a self-contained AI handoff",
    )
    p.add_argument(
        "--unity-schema-manifest", help="Frozen TypeTree donors and optional pinned IL2CPP layout sources during Unity conversion"
    )
    p.add_argument(
        "--code-source", help="Exact original JS file present by SHA/bytes in this package or frozen resource candidate"
    )
    p.add_argument(
        "--module-contract", help="Reviewed source-bound typed module contract for the complete Unity candidate"
    )
    p.add_argument(
        "--module-selectors",
        help="Exact classId/methodId roots; infer provable types and close dependencies, optionally using --module-contract as evidence",
    )
    p.add_argument(
        "--configuration-table",
        help="Exact source-bound runtime JSON table accepted by the selected module configuration adapter",
    )
    p.add_argument(
        "--reuse-candidate",
        help="Frozen complete resource candidate to compose with recovered modules, without redecoding source resources",
    )
    p.add_argument("--expected-candidate", help="Required exact SHA256 of the frozen candidate owning manifest")
    p.add_argument(
        "--numeric-code-contract",
        help="Explicit source identity and numeric Label-field or reviewed static Number-method contract; fresh package conversion only",
    )
    p.add_argument(
        "--reuse-source-stages",
        help="Reuse verified inspect and normalize stages in a fresh package. If an older checkpoint is rejected, "
        "omit this option and recompute in a new output directory",
    )
    p.add_argument("--input-set", help="Explicit local root and provenance manifest (schema 1). Replaces --source for fresh package or image-resource conversion")
    p.add_argument("--target", choices=["unity", "unity6", UNITY_PROFILE],
                   help="Candidate engine/profile; every conversion targets Unity 6")
    p.add_argument(
        "--package",
        action="store_true",
        help="Inventory all input files and generate self-contained recovery workspaces",
    )
    p.add_argument(
        "--out", "--output", help="Fresh output directory disjoint from the inputs. Package targets use UnityProject/"
    )
    p.add_argument("--resume", help="Resume a conversion with identity/hash checks; packages also require --input-set")
    p.add_argument("--recipe", help="Reusable JSON input/selection options; combine with --out")
    p.add_argument("--offline", action="store_true", help="Explicitly generate and verify an offline candidate only")
    p.add_argument("--namespace", help="Namespace for generated code in supported Creator and image-resource routes")
    p.add_argument(
        "--source-profile",
        type=_source_profile, metavar="PROFILE",
        help="Exact Creator source profile when version evidence is missing, or explicit supported image-resource profile",
    )
    pick = p.add_mutually_exclusive_group()
    pick.add_argument("--asset-index", type=int, action="append", help="Select a Creator source entry. Repeat for multiple entries, or use --all-assets for the whole bundle")
    pick.add_argument(
        "--all-assets", action="store_true", help="Explicitly select every bundle entry (project default)"
    )
    p.add_argument("--dependency-source", action="append", default=[], help="Explicit Unity dependency container or Creator slice bundle. Repeat for multiple dependencies")
    p.add_argument("--evidence-source", action="append", default=[], help="Extra Creator bundle evidence input for slice conversion. Repeat for multiple sources")
    p.add_argument("--bindings", help="Reviewed binding JSON for Creator slice target planning")
    p.add_argument("--animation", action="append", help="Explicit animation input for Creator slice target planning. Repeat for multiple inputs")
    p.add_argument(
        "--native",
        action="store_true",
        help="After a supported fresh conversion, execute bounded native import. Cannot combine with --offline, --resume or --recipe",
    )
    p.add_argument("--native-out", help="Fresh separate native workspace; default OUTPUT-native")
    p.add_argument("--unity-editor", help="Exact installed Unity executable for --native")
    p.add_argument(
        "--native-budget-seconds",
        type=int,
        default=1200,
        help="Method budget per Editor, 1..1200; each window is at most 30 minutes",
    )
    p.add_argument(
        "--remote-manifest",
        help="Explicit URL/path/SHA/byte downloads; Cocos requires --input-set, Unity accepts an explicit source container",
    )
    p.add_argument("--remote-cache-root", help="Read-only root for paths in the remote manifest")
    p.add_argument("--acquisition-out", help="Fresh acquired-files workspace; default OUTPUT-acquired")
    p.add_argument("--remote-budget-seconds", type=int, default=900, help="Acquisition budget, 30..3600 seconds")
    command_help(
        p,
        conditions=(
            "For a Unity container, pass --source-family unity --source FILE --target unity6 --out NEW_DIR. With auto, a recognized Unity header selects this route. Choose --unity-dependency-manifest or repeat --dependency-source.",
            "For a Creator package, pass --source PACKAGE --target unity6 --out NEW_DIR, or replace --source with --input-set MANIFEST. Keep slice options for the slice route.",
            "For a Creator bundle slice, pass --source config.json --target unity --out NEW_DIR --asset-index INDEX (or --all-assets). Supply --source-profile when engineVersion is absent. An editable Creator project.json can omit the slice selection.",
            "Image resources use --source-family other --source DIRECTORY --target unity6 --out NEW_DIR, with --input-set as an alternative to --source. Choose egret for the supported Egret resource profile.",
            "Use --recipe RECIPE.json --out NEW_DIR without explicit source, target or slice inputs.",
            "Use --resume RUN_DIR for a slice, or --resume RUN_DIR --input-set MANIFEST for a package. Reuse the recorded inputs and output.",
            "To compose a frozen candidate, pass --reuse-candidate ROOT --expected-candidate SHA256 --code-source FILE with --module-contract or --module-selectors, plus --target unity6 --out NEW_DIR.",
        ),
        inputs=("A local container, project, bundle index or resource directory, or a pinned input set/recipe. A resume or candidate reuse requires the original frozen artifacts.",),
        effects=(
            "Writes the isolated candidate and recovery evidence to the output or resumed workspace. Unity conversion can start UnityPy and AssetRipper.",
            "--native starts the applicable Editor in a separate native workspace. Eligible --remote-manifest routes can download inputs.",
        ),
        next_steps=("Check conversion-result.json (package/Unity) or manifest.json (slice) and review unresolved dependencies and verification status before native validation or adoption.",),
    )


class _ConvertLocals:
    """Names the steps of one _convert() call share (the former locals of _convert)."""
    __slots__ = (
        'acquisition_out', 'typed_settings', 'unity_parse_limits',
    )


class _Converted:
    """A phase returned from the split function: `value` is what the function returns."""
    __slots__ = ('value',)

    def __init__(self, value):
        self.value = value


@actions.handle("convert")
def _convert(args, *, usage_parser):
    cv = _ConvertLocals()
    converted = _convert_typed_settings(cv, args, usage_parser)
    if converted is not None:
        return converted.value
    converted = _convert_generic_family(cv, args, usage_parser)
    if converted is not None:
        return converted.value
    converted = _convert_unity_source(cv, args, usage_parser)
    if converted is not None:
        return converted.value
    converted = _convert_option_checks(cv, args, usage_parser)
    if converted is not None:
        return converted.value
    converted = _convert_package(cv, args, usage_parser)
    if converted is not None:
        return converted.value
    return _convert_pipeline(cv, args, usage_parser)


def _convert_typed_settings(cv, args, usage_parser):
    """Parse limits, system font, typed numeric settings and code-language options."""
    cv.unity_parse_limits = {
        k: v
        for k, v in [
            ("objectValues", getattr(args, "unity_object_value_limit", None)),
            ("containerValues", getattr(args, "unity_container_value_limit", None)),
        ]
        if v is not None
    } or None
    if args.unity_system_fonts and (
        args.target not in ("unity", "unity6", UNITY_PROFILE)
        or args.source_family not in ("auto", "cocos")
        or args.source_profile not in (None, PROFILE)
        or args.recipe
        or args.resume
        or args.reuse_candidate
    ):
        usage_parser.error("--unity-system-fonts coretext requires a fresh Cocos bundle conversion to Unity")
    typed_requested = any(
        (
            args.code_source,
            args.module_contract,
            args.module_selectors,
            args.configuration_table,
            args.reuse_candidate,
            args.expected_candidate,
        )
    )
    cv.typed_settings = None
    if typed_requested:
        if args.target not in ("unity", "unity6", UNITY_PROFILE) or not args.out:
            usage_parser.error("Typed package modules require --target unity6 and a fresh --out")
        if any(
            (
                args.numeric_code_contract,
                args.resume,
                args.recipe,
                args.asset_index,
                args.all_assets,
                args.bindings,
                args.animation,
                args.native,
                args.remote_manifest,
            )
        ):
            usage_parser.error(
                "Typed package modules use fresh local package/candidate assembly; numeric/slice/resume/native/remote flags cannot combine"
            )
        from grea.recovery.pipeline.package_modules import settings as module_settings

        cv.typed_settings = module_settings(
            args.code_source, args.module_contract, args.module_selectors, args.configuration_table
        )
        if args.reuse_candidate:
            if not args.expected_candidate or any(
                (
                    args.source,
                    args.input_set,
                    args.reuse_source_stages,
                    args.layout,
                    args.namespace,
                    args.provider_python,
                    args.asset_ripper,
                    args.format,
                )
            ):
                usage_parser.error(
                    "Frozen candidate composition requires --expected-candidate and excludes fresh source/layout/provider options"
                )
            from grea.recovery.pipeline.package_modules import assemble

            result = assemble(args.reuse_candidate, args.expected_candidate, args.out, cv.typed_settings)
            drafts = result.get("codeDrafts") or {}
            draft_summary = {k: v for k, v in drafts.items() if k != "files"}
            draft_summary["generatedFiles"] = len(drafts.get("files", []))
            return _Converted(outcome.finish(
                dict(
                    status=result["status"],
                    completed=result["completed"],
                    projects=result["projects"],
                    codeModules=result.get("codeModules"),
                    codeDrafts=draft_summary,
                    report=str(Path(args.out).resolve() / "conversion-result.json"),
                ),
                Path(args.out).resolve(),
                outcome.simple_reason(result),
                result["status"],
            ))
        if args.expected_candidate:
            usage_parser.error("--expected-candidate requires --reuse-candidate")
        if args.source_family not in ("auto", "cocos"):
            usage_parser.error(
                "Fresh typed JS package conversion currently requires Cocos; use frozen Unity resources for other source routes"
            )
    if args.numeric_code_contract and any(
        (args.resume, args.recipe, args.reuse_source_stages, args.asset_index, args.bindings, args.animation)
    ):
        usage_parser.error("--numeric-code-contract requires fresh package source stages")
    if args.format is not None and (args.resume or args.recipe):
        usage_parser.error(
            "--format requires a fresh package conversion; resume/recipe retain their declared contract"
        )


def _convert_generic_family(cv, args, usage_parser):
    """Source family selection and conversion of a generic (non-Unity, non-package) source family."""
    typed_settings, unity_parse_limits = cv.typed_settings, cv.unity_parse_limits
    generic_selection = None
    generic_family = (
        args.source_family
        if args.source_family in ("laya", "layaair", "egret", "eraget", "custom", "other")
        else None
    )
    if args.source_family == "auto" and args.source_profile in (
        "generic-image-resources-v1",
        "egret-custom-resource-plist-v1",
    ):
        generic_family = "egret" if args.source_profile == "egret-custom-resource-plist-v1" else "other"
    if args.input_set and args.source_family == "auto":
        from grea.recovery.inputs import input_set

        generic_selection = input_set(args.input_set)
        if generic_selection["sourceProfile"] == "generic-image-resources-v1":
            generic_family = "other"
        elif generic_selection["sourceProfile"] == "egret-custom-resource-plist-v1":
            generic_family = "egret"
    if generic_family:
        if args.unity_system_fonts:
            usage_parser.error("CoreText system fonts require a Cocos bundle")
        if args.native_unity_controls:
            usage_parser.error("--native-unity-controls requires a Cocos package conversion")
        if typed_settings:
            usage_parser.error("Typed JS modules require a Cocos package or an explicit frozen resource candidate")
        if args.target not in ("unity", "unity6", UNITY_PROFILE):
            usage_parser.error("Non-Cocos sources target Unity 6 only. Use --target unity6")
        if not all((args.source or args.input_set, args.target, args.out)) or (args.source and args.input_set):
            usage_parser.error(
                "Image-resource conversion requires --source or --input-set, --target unity6 and --out"
            )
        if args.source_profile and args.source_profile not in (
            "generic-image-resources-v1",
            "egret-custom-resource-plist-v1",
        ):
            usage_parser.error("Resource sources require a supported explicit resource profile")
        if unity_parse_limits or any(
            (
                args.resume,
                args.recipe,
                args.reuse_source_stages,
                args.numeric_code_contract,
                args.provider_python,
                args.asset_ripper,
                args.unity_texture_cache,
                args.unity_schema_manifest,
                args.unity_dependency_manifest,
                args.unity_quarantine_invalid_textures,
                args.asset_index,
                args.all_assets,
                args.bindings,
                args.animation,
                args.dependency_source,
                args.evidence_source,
                args.provider_budget_seconds != 600,
            )
        ):
            usage_parser.error(
                "Initial generic image profile supports explicit local roots; source adapters, remote manifests and source code binding are pending"
            )
        if not args.remote_manifest and any(
            (args.remote_cache_root, args.acquisition_out, args.remote_budget_seconds != 900)
        ):
            usage_parser.error("Remote options require --remote-manifest")
        acquired = None
        remote_settings = None
        conversion_input_set = args.input_set
        if args.remote_manifest:
            if not args.input_set:
                usage_parser.error("Egret remote acquisition requires an explicit --input-set")
            from grea.recovery.inputs import input_set

            generic_selection = generic_selection or input_set(args.input_set)
            if generic_selection["sourceProfile"] != "egret-custom-resource-plist-v1":
                usage_parser.error(
                    "Generic family image acquisition is pending; remote resource roots require the reviewed Egret profile"
                )
            from grea.recovery.pipeline.acquisition import prepare

            cv.acquisition_out = (
                Path(args.acquisition_out).resolve()
                if args.acquisition_out
                else Path(args.out).resolve().with_name(Path(args.out).resolve().name + "-acquired")
            )
            remote_settings = prepare(
                args.remote_manifest,
                cv.acquisition_out,
                generic_selection,
                args.remote_cache_root,
                args.remote_budget_seconds,
                [Path(args.out).resolve()],
            )
        if args.native and args.offline:
            usage_parser.error("--native cannot combine with --offline")
        if not args.native and any(
            (args.native_out, args.unity_editor, args.native_budget_seconds != 1200)
        ):
            usage_parser.error("native options require --native")
        settings = None
        if args.native:
            from grea.recovery.editor.orchestration import options
            from grea.recovery.inputs import input_set

            generic_selection = generic_selection or (input_set(args.input_set) if args.input_set else None)
            roots = [r["path"] for r in generic_selection["inputs"]] if generic_selection else [args.source]
            if remote_settings:
                roots.append(cv.acquisition_out)
            settings = options(
                args.out,
                args.target,
                args.native_out,
                args.unity_editor,
                args.native_budget_seconds,
                roots,
            )
        if remote_settings:
            from grea.recovery.pipeline.acquisition import acquire

            acquired = acquire(remote_settings, args.offline)
            conversion_input_set = str(acquired["inputSet"])
        from grea.recovery.pipeline.resource_package import convert as convert_images

        result = convert_images(
            args.source,
            args.target,
            args.out,
            args.namespace or DEFAULT_NAMESPACE,
            args.offline,
            conversion_input_set,
            args.format or "none",
            generic_family,
            args.source_profile,
        )
        if acquired:
            from grea.recovery.pipeline.acquisition import attach

            attach(result, args.out, acquired)
        summary = dict(
            status=result["workflowStatus"],
            completed=result["completed"],
            resultKind=result["resultKind"],
            sourceFamily=result["sourceFamily"],
            sourceProfile=result["sourceProfile"],
            completionScope=result["completionScope"],
            sourceSpriteFrames=result["sourceSpriteFrames"],
            derivedFullImageFrames=result.get("derivedFullImageFrames", 0),
            sourceData=result.get("sourceData"),
            projects=result["projects"],
            diagnostics=result["diagnostics"],
            report=str(Path(args.out).resolve() / "conversion-result.json"),
        )
        if settings:
            from grea.recovery.editor.orchestration import run

            summary["nativeExecution"] = run(result, settings)
        reason = outcome.simple_reason(result) or outcome.native_reason(summary.get("nativeExecution"))
        if reason is None and not result["projects"]:
            reason = outcome.issue("NO_PROJECT", "没有生成工程。")
        path = Path(args.out).resolve() / result["projects"][0]["path"] if result["projects"] else None
        return _Converted(outcome.finish(summary, path, reason, result["workflowStatus"]))


def _convert_unity_source(cv, args, usage_parser):
    """Conversion of a Unity source project."""
    typed_settings, unity_parse_limits = cv.typed_settings, cv.unity_parse_limits
    source_file = Path(args.source) if args.source else None
    unity_source = args.source_family == "unity"
    if args.source_family == "auto" and source_file and source_file.is_file():
        from grea.recovery.io import safe as safe_source
        from grea.recovery.sources.unity_serialized import container_kind

        with safe_source(source_file).open("rb") as stream:
            unity_source = container_kind(stream.read(16)) is not None
    if unity_source:
        if args.unity_system_fonts:
            usage_parser.error("CoreText system fonts require a Cocos bundle")
        if args.native_unity_controls:
            usage_parser.error("--native-unity-controls requires a Cocos package conversion")
        if typed_settings:
            usage_parser.error("Reuse the frozen Unity resource candidate for source-bound module assembly")
        if args.numeric_code_contract:
            usage_parser.error("Numeric JS code contracts require Cocos package sources")
        if args.native and args.offline:
            usage_parser.error("--native cannot combine with --offline")
        if not args.native and any(
            (args.native_out, args.unity_editor, args.native_budget_seconds != 1200)
        ):
            usage_parser.error("native options require --native")
        if args.target not in ("unity", "unity6", UNITY_PROFILE):
            usage_parser.error("Unity sources target Unity 6 only. Use --target unity6")
        if not all((args.source, args.out)):
            usage_parser.error("Unity source requires --source and --out")
        args.provider_python = provider_path("unitypy", args.provider_python)
        args.asset_ripper = provider_path("assetripper", args.asset_ripper)
        if args.native and not args.unity_editor:
            args.unity_editor = unity_editor()
        if any(
            (
                args.input_set,
                args.resume,
                args.recipe,
                args.reuse_source_stages,
                args.asset_index,
                args.all_assets,
                args.bindings,
                args.animation,
                args.evidence_source,
                args.source_profile,
                args.namespace,
            )
        ):
            usage_parser.error(
                "Unity source profile accepts explicit bundle/dependency/texture inputs; input sets/slice options are not implemented"
            )
        if not args.remote_manifest and any(
            (args.remote_cache_root, args.acquisition_out, args.remote_budget_seconds != 900)
        ):
            usage_parser.error("remote options require --remote-manifest")
        if args.unity_dependency_manifest and args.dependency_source:
            usage_parser.error("Choose --unity-dependency-manifest or explicit --dependency-source")
        native_settings = None
        remote_settings = None
        acquired = None
        protected = []
        if args.native or args.remote_manifest:
            from grea.recovery.unity.unity_acquisition import protected_inputs

            protected = protected_inputs(
                args.source,
                args.dependency_source,
                args.unity_texture_cache,
                args.unity_schema_manifest,
                args.unity_dependency_manifest,
                args.provider_python,
                args.asset_ripper,
            )
        if args.remote_manifest:
            from grea.recovery.unity.unity_acquisition import prepare
            from grea.recovery.io import safe

            if safe(args.out).exists():
                usage_parser.error("Choose a fresh conversion output before acquisition")
            cv.acquisition_out = safe(args.acquisition_out or str(args.out) + "-acquired")
            remote_settings = prepare(
                args.source,
                cv.acquisition_out,
                args.remote_manifest,
                args.remote_cache_root,
                args.remote_budget_seconds,
                [*protected, safe(args.out)],
            )
            protected.extend([cv.acquisition_out, remote_settings["manifest"]])
            if remote_settings["cache"]:
                protected.append(remote_settings["cache"])
        if args.native:
            from grea.recovery.editor.orchestration import options

            native_settings = options(
                args.out,
                args.target,
                args.native_out,
                args.unity_editor,
                args.native_budget_seconds,
                protected,
            )
        inputs = dict(
            dependencies=args.dependency_source,
            texture_cache=args.unity_texture_cache,
            dependency_manifest=args.unity_dependency_manifest,
        )
        if remote_settings:
            from grea.recovery.pipeline.acquisition import acquire
            from grea.recovery.unity.unity_acquisition import merge

            acquired = acquire(remote_settings, args.offline)
            inputs = merge(
                acquired, **{k: inputs[k] for k in ("texture_cache", "dependency_manifest", "dependencies")}
            )
        from grea.recovery.unity.recover_unity import convert as convert_unity

        result = convert_unity(
            args.source,
            args.out,
            args.provider_python,
            args.asset_ripper,
            args.provider_budget_seconds,
            schema_manifest=args.unity_schema_manifest,
            quarantine_invalid_textures=args.unity_quarantine_invalid_textures,
            export_scope=args.unity_export_scope,
            code_evidence=args.unity_code_evidence,
            reuse_inspection=args.unity_reuse_inspection,
            prepared_textures=args.unity_prepared_textures,
            reuse_export=args.unity_reuse_provider_export,
            layout_path=args.layout,
            parse_limits=unity_parse_limits,
            editable_shaders=args.unity_editable_shaders,
            **inputs,
        )
        if acquired:
            from grea.recovery.unity.unity_acquisition import attach

            attach(result, args.out, acquired)
        if native_settings:
            from grea.recovery.unity.unity_native import finish_conversion

            result = finish_conversion(result, native_settings, args.format or "none")
        native = result.get("nativeExecution")
        reason = outcome.simple_reason(result)
        if reason is None and native is not None and native.get("status") not in UNITY_SOURCE_IMPORTED:
            reason = outcome.issue("NATIVE_IMPORT_INCOMPLETE", "Unity 导入没有完成或有核对没通过，见 nativeExecution 的报告。")
        return _Converted(outcome.finish(
            dict(
                status=result["status"],
                completed=result["completed"],
                resultKind=result["resultKind"],
                sourceFamily="unity",
                projects=result["projects"],
                diagnostics=[
                    {k: d.get(k) for k in ("code", "references", "message")} for d in result["diagnostics"]
                ],
                nativeExecution=result.get("nativeExecution"),
                remoteAcquisition=result.get("acquisition"),
                format=result["format"],
                report=str(Path(args.out).resolve() / "conversion-result.json"),
            ),
            Path(args.out).resolve() / "UnityProject",
            reason,
            result["status"],
        ))


def _convert_option_checks(cv, args, usage_parser):
    """Remote manifest, native, reuse and resume option checks; resumed input sets."""
    unity_parse_limits = cv.unity_parse_limits
    if (
        args.unity_export_scope != "reachable"
        or args.unity_code_evidence
        or args.unity_reuse_inspection
        or args.unity_prepared_textures
        or args.unity_reuse_provider_export
    ):
        usage_parser.error("Unity bulk export/code evidence require a Unity source")
    if (
        unity_parse_limits
        or args.provider_python
        or args.asset_ripper
        or args.unity_texture_cache
        or args.unity_schema_manifest
        or args.unity_dependency_manifest
        or args.unity_quarantine_invalid_textures
        or args.unity_editable_shaders
        or (args.provider_budget_seconds != 600)
    ):
        usage_parser.error("Unity provider options require a Unity source")
    from grea.recovery.pipeline.convert import convert, resume, recipe

    if not args.remote_manifest and any(
        (args.remote_cache_root, args.acquisition_out, args.remote_budget_seconds != 900)
    ):
        usage_parser.error("remote options require --remote-manifest")
    if args.remote_manifest and (not args.input_set or args.resume):
        usage_parser.error("--remote-manifest requires a fresh conversion with explicit --input-set")
    if not args.native and any(
        (args.native_out, args.unity_editor, args.native_budget_seconds != 1200)
    ):
        usage_parser.error("native options require --native")
    if args.native and (args.offline or args.resume or args.recipe):
        usage_parser.error(
            "--native requires a fresh package conversion and cannot combine with --offline/--resume/--recipe"
        )
    if args.reuse_source_stages and (not args.input_set):
        usage_parser.error("--reuse-source-stages requires --input-set and fresh --out")
    if args.resume and args.input_set:
        if any(
            (
                args.source,
                args.target,
                args.out,
                args.recipe,
                args.asset_index,
                args.all_assets,
                args.bindings,
                args.dependency_source,
                args.evidence_source,
                args.animation,
                args.source_profile,
                args.namespace,
                args.package,
                args.reuse_source_stages,
            )
        ):
            usage_parser.error("package resume accepts --resume, --input-set and optional --offline only")
        from grea.recovery.pipeline.package import resume_package

        result = resume_package(args.resume, args.input_set, args.offline, layout_path=args.layout)
        return _Converted(outcome.finish(
            dict(
                status=result["workflowStatus"],
                resultKind=result["resultKind"],
                completed=result["completed"],
                projects=result["projects"],
                report=str(Path(args.resume).resolve() / "conversion-result.json"),
            ),
            Path(args.resume).resolve(),
            outcome.package_reason(result["completed"], result.get("structuredRecovery"), result["projects"]),
            result["workflowStatus"],
        ))


def _convert_package(cv, args, usage_parser):
    """Package-mode conversion."""
    typed_settings = cv.typed_settings
    source_path = Path(args.source) if args.source else None
    package_mode = (
        args.input_set
        or args.package
        or args.target == "unity6"
        or (
            source_path is not None
            and (
                source_path.suffix.lower() in (".apk", ".wxapkg")
                or (source_path.is_dir() and (not args.asset_index) and (not args.recipe))
            )
        )
    )
    if (args.numeric_code_contract or typed_settings) and (not package_mode):
        usage_parser.error("Source-bound code contracts require package conversion")
    if package_mode:
        if (
            not all((args.source or args.input_set, args.target, args.out))
            or (args.source and args.input_set)
            or any(
                (
                    args.resume,
                    args.recipe,
                    args.asset_index,
                    args.dependency_source,
                    args.evidence_source,
                    args.bindings,
                    args.animation,
                    args.source_profile and args.input_set,
                )
            )
        ):
            usage_parser.error("package conversion requires one of --source or --input-set, plus --target and --out. Slice options are unsupported")
        from grea.recovery.pipeline.package import convert_package

        selection = None
        if args.input_set and (args.native or args.remote_manifest):
            from grea.recovery.inputs import input_set

            selection = input_set(args.input_set)
        acquired = None
        remote_settings = None
        cv.acquisition_out = (
            Path(args.acquisition_out).resolve()
            if args.acquisition_out
            else Path(args.out).resolve().with_name(Path(args.out).resolve().name + "-acquired")
        )
        if args.remote_manifest:
            from grea.recovery.pipeline.acquisition import prepare

            remote_settings = prepare(
                args.remote_manifest,
                cv.acquisition_out,
                selection,
                args.remote_cache_root,
                args.remote_budget_seconds,
                [Path(args.out).resolve()],
            )
        native_settings = None
        if args.native:
            from grea.recovery.editor.orchestration import options

            if args.input_set:
                source_roots = [r["path"] for r in selection["inputs"]]
            else:
                source_roots = [args.source]
            if remote_settings:
                source_roots.append(cv.acquisition_out)
            native_settings = options(
                args.out,
                args.target,
                args.native_out,
                args.unity_editor,
                args.native_budget_seconds,
                source_roots,
            )
        conversion_input_set = args.input_set
        if remote_settings:
            from grea.recovery.pipeline.acquisition import acquire

            acquired = acquire(remote_settings, args.offline)
            conversion_input_set = str(acquired["inputSet"])
            if args.reuse_source_stages and Path(conversion_input_set).resolve() != Path(args.input_set).resolve():
                raise ValueError("New acquired files require fresh source stages; acquired evidence is preserved")
        result = convert_package(
            args.source,
            args.target,
            args.out,
            args.namespace or DEFAULT_NAMESPACE,
            args.offline,
            conversion_input_set,
            reuse_source_stages=args.reuse_source_stages,
            format_profile=args.format or "none",
            code_contract=args.numeric_code_contract,
            layout_path=args.layout,
            typed_modules=typed_settings,
            declared_profile=args.source_profile,
            system_fonts=bool(args.unity_system_fonts),
            native_unity_controls=args.native_unity_controls,
        )
        if acquired:
            from grea.recovery.pipeline.acquisition import attach

            attach(result, args.out, acquired)
        summary = dict(
            status=result["workflowStatus"],
            resultKind=result["resultKind"],
            completed=result["completed"],
            projects=result["projects"],
            format=result.get("format"),
            inputFiles=result["inputFiles"],
            inputBytes=result["inputBytes"],
            diagnostics=len(result["diagnostics"]),
            nextAction=result["nextAction"],
            report=str(Path(args.out).resolve() / "conversion-result.json"),
        )
        if acquired:
            summary["remoteAcquisition"] = dict(acquired["summary"], receipt=str(acquired["receipt"]))
        if native_settings:
            from grea.recovery.editor.orchestration import run

            summary["nativeExecution"] = run(result, native_settings)
            if summary["nativeExecution"]["status"] != "not_run":
                summary["nextAction"] = dict(
                    code="REVIEW_NATIVE_AND_SOURCE_GAPS",
                    message="Review native receipt; source/visual/business gaps remain separate",
                )
        reason = outcome.package_reason(result["completed"], result.get("structuredRecovery"), result["projects"],
                                        summary.get("nativeExecution"))
        project = next((row["path"] for row in result["projects"] if row.get("path") == "UnityProject"),
                       result["projects"][0]["path"] if result["projects"] else None)
        path = Path(args.out).resolve() / project if project else None
        return _Converted(outcome.finish(summary, path, reason, result["workflowStatus"]))


def _convert_pipeline(cv, args, usage_parser):
    """Grea format, native and resume dispatch, then the ordinary conversion pipeline."""
    from grea.recovery.pipeline.convert import convert, recipe, resume
    if args.format == "grea":
        usage_parser.error("--format grea requires a fresh package conversion")
    if args.native:
        usage_parser.error("--native requires package conversion (use --target unity6 or --package)")
    if args.native_unity_controls:
        usage_parser.error("--native-unity-controls requires a Cocos package conversion")
    if args.resume:
        if any(
            (
                args.source,
                args.target,
                args.out,
                args.source_profile,
                args.asset_index,
                args.all_assets,
                args.dependency_source,
                args.evidence_source,
                args.bindings,
                args.animation,
                args.offline,
                args.recipe,
                args.namespace,
            )
        ):
            usage_parser.error("--resume cannot be combined with conversion inputs")
        result = resume(args.resume)
    elif args.recipe:
        if not args.out or any(
            (
                args.source,
                args.target,
                args.source_profile,
                args.asset_index,
                args.all_assets,
                args.dependency_source,
                args.evidence_source,
                args.bindings,
                args.animation,
                args.namespace,
            )
        ):
            usage_parser.error("--recipe requires --out and cannot be combined with explicit input options")
        result = convert(output=args.out, offline=args.offline, **recipe(args.recipe))
    else:
        if not all((args.source, args.target, args.out)):
            usage_parser.error("convert requires --source, --target and --out (or --resume)")
        result = convert(
            args.source,
            args.target,
            args.out,
            args.namespace or DEFAULT_NAMESPACE,
            args.source_profile,
            args.asset_index,
            args.all_assets,
            args.dependency_source,
            args.evidence_source,
            args.bindings,
            args.animation,
            args.offline,
            system_fonts=bool(args.unity_system_fonts),
        )
    return outcome.finish(
        dict(
            status=result["workflowStatus"],
            resultKind=result["resultKind"],
            completed=result["completed"],
            project=result["project"],
            diagnostics=len(result["diagnostics"]),
            validation=result["validation"],
            nextAction=result["nextAction"],
            report=result.get("report") or str(Path(args.out).resolve() / "manifest.json"),
        ),
        result["project"],
        outcome.simple_reason(result, failed=("failed",)),
        result["workflowStatus"],
    )


@actions.declare("hydrate-unity")
def _hydrate_unity_parameters(sub):
    p = sub.add_parser(
        "hydrate-unity", help="Resolve explicit WeChat texture keys against a pinned local ASTC or DDS/DXT5 cache pool"
    )
    p.add_argument("--source", required=True)
    p.add_argument("--texture-cache", required=True)
    p.add_argument(
        "--selection-manifest",
        help="Frozen source SHA and exact Texture2D file/pathId/rawSha256/logicalPath selection; unselected objects stay unchanged and pending",
    )
    p.add_argument("--provider-python", help="Override the managed UnityPy interpreter")
    p.add_argument("--out", required=True)
    p.add_argument("--budget-seconds", type=int, default=120)


@actions.handle("hydrate-unity")
def _hydrate_unity(args, *, usage_parser):
    from grea.recovery.unity.unity_textures import hydrate

    result = hydrate(
        args.source,
        args.texture_cache,
        provider_path("unitypy", args.provider_python),
        args.out,
        args.budget_seconds,
        args.selection_manifest,
    )
    return (result, 0 if result["status"] == "hydrated" else 1)


@actions.declare("index-unity")
def _index_unity_parameters(sub):
    p = sub.add_parser(
        "index-unity", help="Index exact serialized files and PPtr IDs from an explicit frozen bundle list"
    )
    p.add_argument("--manifest", required=True)
    p.add_argument("--provider-python", help="Override the managed UnityPy interpreter")
    p.add_argument("--out", required=True)
    p.add_argument("--budget-seconds", type=int, default=600)


@actions.handle("index-unity")
def _index_unity(args, *, usage_parser):
    from grea.recovery.unity.unity_index import catalog as index_unity

    result = index_unity(args.manifest, provider_path("unitypy", args.provider_python), args.out, args.budget_seconds)
    return (result, 0 if result["status"] == "indexed" else 1)


@actions.declare("export-unity")
def _export_unity_parameters(sub):
    p = sub.add_parser(
        "export-unity", help="Export a Unity bundle through an existing fixed AssetRipper in an isolated copy"
    )
    p.add_argument("--source", required=True)
    p.add_argument("--dependency", action="append", default=[], help="Include a source dependency bundle in the isolated export. Repeat for each bundle")
    p.add_argument("--asset-ripper", help="Override the managed AssetRipper 2.0.0 executable")
    p.add_argument("--out", required=True)
    p.add_argument("--budget-seconds", type=int, default=600)
    p.add_argument("--managed-layouts", action="store_true", help="Read serialized player fields using Managed declarations included in the UnityWebData snapshot")


@actions.handle("export-unity")
def _export_unity(args, *, usage_parser):
    from grea.recovery.providers.assetripper import export as export_unity

    result = export_unity(args.source, provider_path("assetripper", args.asset_ripper), args.out, args.budget_seconds,
                          dependencies=args.dependency,managed_layouts=args.managed_layouts)
    return (result, 1)


@actions.declare("inspect-unity")
def _inspect_unity_parameters(sub):
    p = sub.add_parser(
        "inspect-unity", help="Strict typed inspection of an explicit Unity serialized file or AssetBundle"
    )
    p.add_argument("--source", required=True, help="Local Unity serialized file or container to identify and inspect")
    p.add_argument(
        "--schema-manifest",
        help="Frozen TypeTree donors matched by version, platform, script and layout hashes, plus optional pinned IL2CPP layout sources",
    )
    p.add_argument(
        "--provider-python", help="Override the managed Python with UnityPy " + UNITYPY_VERSION
    )
    p.add_argument("--out", required=True, help="Fresh directory for typed object evidence and the inspection receipt")
    p.add_argument("--budget-seconds", type=int, default=120, help="Maximum provider runtime in seconds")
    p.add_argument(
        "--bundle-manifest", help="Inspect every unique container in the explicit frozen bundle pool in one worker"
    )
    p.add_argument(
        "--unity-object-value-limit",
        type=int,
        help="Unity inline value limit per object; default 250000, maximum 1000000; streamed payloads have separate byte limits",
    )
    p.add_argument(
        "--unity-container-value-limit",
        type=int,
        help="Unity inline value limit per input container; default 8000000, maximum 16000000",
    )


@actions.handle("inspect-unity")
def _inspect_unity(args, *, usage_parser):
    unity_parse_limits = {
        k: v
        for k, v in [
            ("objectValues", getattr(args, "unity_object_value_limit", None)),
            ("containerValues", getattr(args, "unity_container_value_limit", None)),
        ]
        if v is not None
    } or None
    from grea.recovery.sources.unity_serialized import inspect as inspect_unity

    if args.bundle_manifest:
        from grea.recovery.unity.unity_batch import inspect_set

        result = inspect_set(
            args.source,
            args.bundle_manifest,
            provider_path("unitypy", args.provider_python),
            args.out,
            args.budget_seconds,
            args.schema_manifest,
            parse_limits=unity_parse_limits,
        )
    else:
        result = inspect_unity(
            args.source,
            provider_path("unitypy", args.provider_python),
            args.out,
            args.budget_seconds,
            schema_manifest=args.schema_manifest,
            parse_limits=unity_parse_limits,
        )
    return (result, 0 if result["status"] == "inspected" else 1)


@actions.declare("freeze-unity-handoff")
def _freeze_unity_handoff_parameters(sub):
    p = sub.add_parser(
        "freeze-unity-handoff", help="Freeze original and acquired input dispositions in an initial Unity-source handoff"
    )
    p.add_argument("--candidate", required=True, help="Complete owned Unity recovery project to update in place")
    p.add_argument("--texture-cache", required=True, help="Acquired texture-cache JSON manifest with file paths relative to the manifest directory")
    p.add_argument("--source-manifest", required=True, help="Original input file inventory JSON with byte counts and SHA-256 digests")
    p.add_argument("--source-root", required=True, help="Root directory for the original source manifest paths")
    p.add_argument("--expected-manifest", required=True, help="Exact SHA-256 of the candidate recovery-manifest.json before freezing")
    p.add_argument("--out", required=True, help="Separate new directory for the freeze journal and receipts, or the same directory to resume this request")


@actions.handle("freeze-unity-handoff")
def _freeze_unity_handoff(args, *, usage_parser):
    from grea.recovery.unity.unity_bulk_freeze import freeze as freeze_unity

    return (
        freeze_unity(
            args.candidate,
            args.texture_cache,
            args.source_manifest,
            args.source_root,
            args.out,
            args.expected_manifest,
        ),
        0,
    )


@actions.declare("freeze-handoff")
def _freeze_handoff_parameters(sub):
    p = sub.add_parser(
        "freeze-handoff", help="Freeze an additive source-native identity and named-code initial handoff"
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--native-contract", required=True)
    p.add_argument("--verification", required=True)
    p.add_argument("--expected-manifest", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--apply-owned", action="store_true")


@actions.handle("freeze-handoff")
def _freeze_handoff(args, *, usage_parser):
    from grea.recovery.pipeline.bulk_handoff import freeze

    return (
        freeze(
            args.candidate,
            args.native_contract,
            args.verification,
            args.out,
            args.expected_manifest,
            args.apply_owned,
        ),
        0,
    )


@actions.declare("export-unity-bulk")
def _export_unity_bulk_parameters(sub):
    p = sub.add_parser(
        "export-unity-bulk", help="Export all frozen prepared containers in one separately bounded AssetRipper stage"
    )
    p.add_argument("--prepared", required=True)
    p.add_argument("--asset-ripper", help="Override the managed AssetRipper 2.0.0 executable")
    p.add_argument("--out", required=True)
    p.add_argument("--budget-seconds", type=int, default=1200)
    p.add_argument("--deadline-utc", required=True)
    p.add_argument("--window-end-utc", required=True)


@actions.handle("export-unity-bulk")
def _export_unity_bulk(args, *, usage_parser):
    unity_parse_limits = {
        k: v
        for k, v in [
            ("objectValues", getattr(args, "unity_object_value_limit", None)),
            ("containerValues", getattr(args, "unity_container_value_limit", None)),
        ]
        if v is not None
    } or None
    from grea.recovery.unity.unity_bulk_prepare import export_prepared

    result = export_prepared(
        args.prepared, provider_path("assetripper", args.asset_ripper), args.out, args.budget_seconds, args.deadline_utc, args.window_end_utc
    )
    return (
        {
            k: result.get(k)
            for k in (
                "status",
                "stage",
                "pid",
                "processExited",
                "exitCode",
                "outputFiles",
                "outputBytes",
                "nativeAssetFiles",
                "sourceUnchanged",
                "error",
            )
        },
        0 if result["status"] == "exported_partial" else 1,
    )


@actions.declare("prepare-unity-bulk")
def _prepare_unity_bulk_parameters(sub):
    p = sub.add_parser(
        "prepare-unity-bulk", help="Resume exact whole-pool texture preparation independently of provider export"
    )
    p.add_argument("--inspection", required=True)
    p.add_argument("--texture-cache", required=True)
    p.add_argument("--capture", required=True)
    p.add_argument("--provider-python", help="Override the managed UnityPy interpreter")
    p.add_argument("--out", required=True)
    p.add_argument("--budget-seconds", type=int, default=1200)
    p.add_argument("--resume", action="store_true")


@actions.handle("prepare-unity-bulk")
def _prepare_unity_bulk(args, *, usage_parser):
    from grea.recovery.unity.unity_bulk_prepare import prepare as prepare_bulk

    result = prepare_bulk(
        args.inspection,
        args.texture_cache,
        args.capture,
        provider_path("unitypy", args.provider_python),
        args.out,
        args.budget_seconds,
        args.resume,
    )
    return (result, 0 if result["status"] == "prepared" else 1)


@actions.declare("preflight")
def _preflight_parameters(sub):
    p = sub.add_parser("preflight", help="Check frozen candidate and classify startup logs without launching an Editor")
    p.add_argument("--candidate", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--log")
    p.add_argument("--progress")


@actions.handle("preflight")
def _preflight(args, *, usage_parser):
    from grea.recovery.editor.preflight import preflight

    from grea.common import GreaError
    from grea.registry import command, tool
    try:
        cli = command(tool('unity_cli'), install=False)
    except GreaError:
        cli = None
    result = preflight(args.candidate, args.out, args.log, args.progress, cli=cli)
    return (
        dict(
            status=result["status"],
            assets=result.get("counts", {}).get("assets", len(result.get("assets", []))),
            spriteFrames=_sprite_frames(result),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


@actions.declare("inspect")
def _inspect_parameters(sub):
    p = sub.add_parser("inspect", description="Inspect selected entries in a Creator editable project or serialized bundle profile.")
    p.add_argument("--source", required=True, help="Local Creator project root or bundle config.json")
    p.add_argument("--source-profile", type=_source_profile, required=True, help="Exact Creator editable-project or bundle profile")
    p.add_argument("--evidence-source", action="append", default=[], help="Extra evidence input for bundle inspection. Repeat as needed")
    p.add_argument("--dependency-source", action="append", default=[], help="Explicit dependency bundle for bundle inspection. Repeat as needed")
    p.add_argument("--asset-index", type=int, action="append", required=True, help="Catalog entry index to inspect. Repeat for multiple entries")
    p.add_argument("--out", required=True, help="Fresh output directory for the source and inspection manifests")
    command_help(
        p,
        conditions=("Editable projects do not accept bundle dependency or evidence flags.",),
        effects=("Writes inspection evidence to --out.",),
        next_steps=("For general file inventory use grea analyze inspect-target. For an explicit Unity file use grea source inspect-unity.",),
    )


@actions.handle("inspect")
def _inspect(args, *, usage_parser):
    if args.source_profile == PROJECT_PROFILE:
        if args.dependency_source or args.evidence_source:
            usage_parser.error("Editable project does not accept bundle dependencies")
        result = inspect_project(args.source, args.asset_index, args.out)
    else:
        result = inspect(args.source, args.asset_index, args.out, args.dependency_source, args.evidence_source, source_profile=args.source_profile)
    return (
        dict(
            status=result["status"],
            assets=result.get("counts", {}).get("assets", len(result.get("assets", []))),
            spriteFrames=_sprite_frames(result),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


@actions.declare("catalog")
def _catalog_parameters(sub):
    p = sub.add_parser("catalog")
    p.add_argument("--source", required=True)
    p.add_argument("--source-profile", choices=[PROJECT_PROFILE], required=True)
    p.add_argument("--out", required=True)


@actions.handle("catalog")
def _catalog(args, *, usage_parser):
    result = catalog(args.source, args.out)
    return (
        dict(
            status=result["status"],
            assets=len(result["selection"]),
            spriteFrames=_sprite_frames(result),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


@actions.declare("normalize")
def _normalize_parameters(sub):
    p = sub.add_parser("normalize")
    p.add_argument("--manifest", required=True)
    p.add_argument("--out", required=True)


@actions.handle("normalize")
def _normalize(args, *, usage_parser):
    if Path(args.manifest).name == "manifest.json" and (Path(args.manifest).parent / "source-manifest.json").is_file():
        from grea.recovery.sources.compiled import fail

        fail("SOURCE_MANIFEST", str(args.manifest), "This is the list of files of the folder; pass source-manifest.json beside it")
    result = normalize(args.manifest, args.out)
    return (
        dict(
            status=result["status"],
            assets=result.get("counts", {}).get("assets", len(result.get("assets", []))),
            spriteFrames=_sprite_frames(result),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


@actions.declare("plan")
def _plan_parameters(sub):
    p = sub.add_parser("plan")
    p.add_argument("--ir", required=True)
    p.add_argument("--static-source-bundle", help="Original JS bundle, parsed only for static constructor fields")
    p.add_argument("--expected-static-source-bundle", help="Expected source bundle SHA-256")
    p.add_argument(
        "--system-font-resolution", help="Explicit macOS CoreText resolution receipt for source system-font Labels"
    )
    p.add_argument("--expected-system-font-resolution", help="Expected resolution receipt SHA-256")
    p.add_argument(
        "--static-font-generation", help="Pinned generated CoreText SDF receipt for an explicitly resolved static face"
    )
    p.add_argument("--expected-static-font-generation", help="Expected generated SDF receipt SHA-256")
    p.add_argument("--namespace", required=True)
    p.add_argument("--bindings")
    p.add_argument(
        "--animation", action="append", help="Select a source AnimationClip ID; default all normalized clips"
    )
    p.add_argument("--target-profile", choices=[UNITY_PROFILE], required=True)
    p.add_argument("--out", required=True)


@actions.handle("plan")
def _plan(args, *, usage_parser):
    result = plan(
        args.ir,
        args.namespace,
        args.out,
        args.bindings,
        args.animation,
        system_font_resolution=args.system_font_resolution,
        expected_system_font_resolution=args.expected_system_font_resolution,
        static_font_generation=args.static_font_generation,
        expected_static_font_generation=args.expected_static_font_generation,
        static_source_bundle=args.static_source_bundle,
        expected_static_source_bundle=args.expected_static_source_bundle,
    )
    return (
        dict(
            status=result["status"],
            assets=result.get("counts", {}).get("assets", len(result.get("assets", []))),
            spriteFrames=_sprite_frames(result),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


@actions.declare("export")
def _export_parameters(sub):
    p = sub.add_parser("export")
    p.add_argument("--plan", required=True)
    p.add_argument("--label-profile", help="Project-declared Creator Label subclasses, source evidence, font and locale/style mappings for Unity")
    p.add_argument("--out", required=True)


@actions.handle("export")
def _export(args, *, usage_parser):
    from grea.recovery.targets.unity import dispatch_export

    result = dispatch_export(args.plan, args.out, label_profile=args.label_profile)
    output_path = Path(args.out).resolve()
    if output_path.is_relative_to(Path.cwd() / "outputs"):
        incremental.register(output_path, Path.cwd())
    return (
        dict(
            status=result["status"],
            assets=result.get("counts", {}).get("assets", len(result.get("assets", []))),
            spriteFrames=_sprite_frames(result),
            counts=result.get("counts", {}),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


@actions.declare("verify")
def _verify_parameters(sub):
    p = sub.add_parser(
        "verify",
        description="Unity import instructions are limited to 256 MiB and checked against the candidate manifest.",
    )
    p.add_argument("--candidate", required=True)
    p.add_argument("--level", choices=["static", "editor"], default="static")
    p.add_argument("--editor-readback-sha256", help="SHA-256 of the completed Unity editor-readback.json")
    p.add_argument("--source-prefabs-readback-sha256", help="Matching source-prefabs-readback.json SHA-256")
    p.add_argument("--out", required=True)


@actions.handle("verify")
def _verify(args, *, usage_parser):
    from grea.recovery.io import safe
    from grea.recovery.io import stage_manifest

    profile = stage_manifest(safe(args.candidate)).get("targetProfile")
    pins = (args.editor_readback_sha256, args.source_prefabs_readback_sha256)
    if any((p is not None for p in pins)):
        if profile != UNITY_PROFILE or args.level != "editor" or (not all(pins)):
            raise ValueError("Paired native receipt pins require Unity verify --level editor")
        result = verify(args.candidate, args.out, args.level, readback_pins=pins)
    else:
        if profile != UNITY_PROFILE:
            raise ValueError("Only Unity candidates are supported")
        result = verify(args.candidate, args.out, args.level)
    return (
        dict(
            status=result["status"],
            assets=result.get("counts", {}).get("assets", len(result.get("assets", []))),
            spriteFrames=_sprite_frames(result),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


@actions.declare("handoff")
def _handoff_parameters(sub):
    p = sub.add_parser("handoff")
    p.add_argument("--candidate", required=True)
    p.add_argument("--out", required=True)
    p.add_argument(
        "--native-contract",
        action="store_true",
        help="Read existing Sprite importer, actual fileID and Prefab reference evidence",
    )


@actions.handle("handoff")
def _handoff(args, *, usage_parser):
    if args.native_contract:
        from grea.recovery.cocos.cocos_native_contract import export as native_contract

        return (native_contract(args.candidate, args.out), 0)
    result = handoff(args.candidate, args.out)
    return (
        dict(
            status=result["status"],
            assets=result.get("counts", {}).get("assets", len(result.get("assets", []))),
            spriteFrames=_sprite_frames(result),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


@actions.declare("diff")
def _diff_parameters(sub):
    p = sub.add_parser("diff")
    p.add_argument("--before", required=True)
    p.add_argument("--after", required=True)
    p.add_argument("--out", required=True)


@actions.handle("diff")
def _diff(args, *, usage_parser):
    result = incremental.diff(args.before, args.after, args.out)
    return (
        dict(
            status=result["status"],
            assets=result.get("counts", {}).get("assets", len(result.get("assets", []))),
            spriteFrames=_sprite_frames(result),
            diagnostics=len(result["diagnostics"]),
            report=str(args.out) + "/manifest.json",
        ),
        1 if result["status"] == "partial" else 0,
    )


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


