"""Public operations for standardizing a recovered Unity asset set."""

import argparse
from grea.contracts.command import Command, structured
from grea.development.result import development_result


def run(args):
    from .recovered_layout import stage
    from .verify_recovered import verify
    from .collect_recovered import collect

    operation = {
        "stage-recovered-layout": stage,
        "verify-recovered-layout": verify,
        "collect-recovered-layout": collect,
    }[args.action]
    return development_result(args, operation=operation)


def direct_commands():
    commands = []
    for action in ("collect-recovered-layout", "stage-recovered-layout", "verify-recovered-layout"):
        parser = argparse.ArgumentParser()
        parser.add_argument("--project", required=True, help="Closed Unity project to read")
        if action != "collect-recovered-layout":
            parser.add_argument("--inventory", required=True, help="Native inventory TSV collected from this project")
        parser.add_argument("--output", required=True, help="Fresh independent output directory")
        if action == "collect-recovered-layout":
            parser.add_argument("--unity-editor", required=True, help="Matching installed Unity Editor executable")
            parser.add_argument(
                "--budget-seconds", type=int, default=1800, help="Native Editor timeout (30..7200 seconds)"
            )
            description = "Collect native asset types and direct references in Unity."
        elif action == "stage-recovered-layout":
            parser.add_argument("--addresses", help="Optional JSON object mapping asset GUIDs to source logical paths")
            description = "Stage recovered assets under GREA paths."
        else:
            parser.add_argument("--before", required=True, help="Original native inventory TSV")
            parser.add_argument("--ledger", required=True, help="Staged layout.jsonl")
            description = "Verify asset identities, bytes, types and dependencies after Unity import."
        commands.append(
            Command(
                "asset",
                action,
                ("asset", action),
                parser,
                {"command": "asset", "action": action},
                description,
                structured(run),
            )
        )
    from .bundle_models import build_parser, prepare

    def prepare_models(args):
        return development_result(args, operation=lambda a: prepare(a.inspections, a.output, a.occupied))

    commands.append(
        Command(
            "asset",
            "prepare-bundle-models",
            ("asset", "prepare-bundle-models"),
            build_parser(),
            {"command": "asset", "action": "prepare-bundle-models"},
            "Prepare pinned static models for native Unity recovery.",
            structured(prepare_models),
        )
    )
    from .verify_visual import verify as verify_visual

    def verify_native(args):
        return development_result(args, operation=verify_visual)

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--paths", required=True, help="UTF-8 file, one existing Unity asset path per line")
    parser.add_argument("--unity-editor", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--budget-seconds", type=int, default=1800)
    commands.append(
        Command(
            "asset",
            "verify-visual-assets",
            ("asset", "verify-visual-assets"),
            parser,
            {"command": "asset", "action": "verify-visual-assets"},
            "Read native visual objects and their persistent references.",
            structured(verify_native),
        )
    )
    from .prepare_visual import prepare as prepare_visual

    def prepare_native(args):
        return development_result(args, operation=prepare_visual)

    parser = argparse.ArgumentParser()
    parser.add_argument("--texture-plan", required=True)
    parser.add_argument("--atlas-plan", required=True)
    parser.add_argument("--font-plan")
    parser.add_argument(
        "--binding-plan", help="Source-proven material texture slots and permitted current pixel identities"
    )
    parser.add_argument(
        "--packable-sprites",
        action="store_true",
        help="Include native Sprite Editor atlas authoring helper; requires com.unity.2d.sprite",
    )
    parser.add_argument("--output", required=True)
    commands.append(
        Command(
            "asset",
            "prepare-visual-assets",
            ("asset", "prepare-visual-assets"),
            parser,
            {"command": "asset", "action": "prepare-visual-assets"},
            "Pin source-derived texture, atlas and dynamic font plans for Unity.",
            structured(prepare_native),
        )
    )
    from .reconstruct_shader import reconstruct

    def shader_source(args):
        return development_result(args, operation=reconstruct)

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="Pinned form.json and numbered GLSL subprogram directory")
    parser.add_argument("--output", required=True)
    commands.append(
        Command(
            "asset",
            "reconstruct-gles-shader",
            ("asset", "reconstruct-gles-shader"),
            parser,
            {"command": "asset", "action": "reconstruct-gles-shader"},
            "Reconstruct editable ShaderLab from serialized GLES source.",
            structured(shader_source),
        )
    )
    from .rebuild_shaders import rebuild

    def rebuild_shaders(args):
        return development_result(args, operation=rebuild)

    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", required=True, help="Directory of text-serialized Shader .asset files with .meta")
    parser.add_argument(
        "--bundle", action="append", help="Pinned AssetBundle supplying programs for form-identical shaders; repeatable"
    )
    parser.add_argument("--output", required=True)
    commands.append(
        Command(
            "asset",
            "rebuild-serialized-shaders",
            ("asset", "rebuild-serialized-shaders"),
            parser,
            {"command": "asset", "action": "rebuild-serialized-shaders"},
            "Rebuild GUID-preserving ShaderLab files from serialized GLES Shader assets.",
            structured(rebuild_shaders),
        )
    )
    return tuple(commands)


HELPERS = (
    "unity_asset_ledger",
    "unity_dependency_audit",
    "static_asset_copy",
    "unity_native_assets",
    "shader_probe",
    "image_alpha_audit",
    "image_contact_sheet",
    "audit_numeric_texture",
    "cocos_assets",
)
OPERATIONS = ("audit_unity_dependencies", "snapshot_unity_assets", "inspect_numeric_texture", "index_assets", "search_assets", "preview_assets", "take_assets")
RECOVERY = "grea.features.asset.recovery"
DEVELOPMENT = "grea.features.asset.development"


def declared_commands():
    from grea.features.adapters import core_commands, helper_commands, stage_commands

    from .library.commands import library_operations
    yield from library_operations(core_commands("asset", OPERATIONS))
    yield from helper_commands("asset", HELPERS)
    if RECOVERY:
        yield from stage_commands("asset", RECOVERY, "recovery")
    if DEVELOPMENT:
        yield from stage_commands("asset", DEVELOPMENT, "development")
    yield from direct_commands()
    from .unity_audio import command as audio_command
    yield audio_command()
    from .fmod_banks import command as fmod_banks_command
    yield fmod_banks_command()
    from .glb_check import command as glb_check_command
    yield glb_check_command()
    from .library.commands import check_sources_command
    yield check_sources_command()
    from .spine_export import command as spine_export_command
    yield spine_export_command()
    from .prepare_audio import command as prepare_audio_command
    yield prepare_audio_command()
    from .verify_audio import command as verify_audio_command
    yield verify_audio_command()
    from .install_audio import command as install_audio_command
    yield install_audio_command()
    from .conversion_repairs import commands as conversion_repairs
    yield from conversion_repairs()
    from .unity_text import command as text_command
    yield text_command()
    from .unity_mixer import command as mixer_command
    yield mixer_command()

    from .audio_routing import commands as audio_routing_commands
    yield from audio_routing_commands()
    from .unity_curves import commands as curve_commands
    yield from curve_commands()
    from .web_scene import commands as web_scene_commands
    yield from web_scene_commands()
    from .unity_scenes import command as scene_command
    yield scene_command()
    from .unity_scene_source import command as prepare_scene_command
    yield prepare_scene_command()
    from .resource_bindings import commands as resource_binding_commands
    yield from resource_binding_commands()

    from .resource_backend import commands as resource_backend_commands
    yield from resource_backend_commands()

    from .spine_official import command as spine_official_command
    yield spine_official_command()
    from .spine_upgrade import command as spine_upgrade_command
    yield spine_upgrade_command()
