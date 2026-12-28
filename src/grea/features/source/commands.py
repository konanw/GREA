"""Command ownership for the source feature."""

HELPERS = (
    "unpack_xapk",
    "unpack_wxapkg",
    "decrypt_v1mmwx_wxapkg",
    "laya_contract_audit",
    "cocos_modules",
)
OPERATIONS = ()
RECOVERY = "grea.features.source.recovery"
DEVELOPMENT = None


def declared_commands():
    from grea.features.adapters import core_commands, helper_commands, stage_commands

    yield from core_commands("source", OPERATIONS)
    yield from helper_commands("source", HELPERS)
    if RECOVERY:
        yield from stage_commands("source", RECOVERY, "recovery")
    if DEVELOPMENT:
        yield from stage_commands("source", DEVELOPMENT, "development")
    from .mono_layouts import command
    yield command()

    from .file_census import command as file_census_command
    yield file_census_command()
    from .adoption_mapping import command as mapping_command
    yield mapping_command()

    from .javascript_provenance import command as config_code_command
    yield config_code_command()

    from .fairygui import fairygui_commands
    yield from fairygui_commands()
    from .fairygui_compare import fairygui_compare_command
    yield fairygui_compare_command()
    from .laya_world import command as laya_world_command
    yield laya_world_command()
    from .laya_game import command as laya_game_command
    yield laya_game_command()
    from .unity_animation_export import unity_animation_commands
    yield from unity_animation_commands()
    from .unity_asset_export import unity_asset_commands
    yield from unity_asset_commands()
    from .tuanjie_normalize import tuanjie_commands
    yield from tuanjie_commands()
    from .laya_export import laya_commands
    yield from laya_commands()
    from .assemble_package import command as assemble_command
    yield assemble_command()
    from .unity_minigame import commands as unity_minigame_commands
    yield from unity_minigame_commands()
    from .unity_minigame_report import command as unity_minigame_report_command
    yield unity_minigame_report_command()
