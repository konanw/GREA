"""Command ownership for the project feature."""

HELPERS = ("unity_pilot", "unity_reference")
OPERATIONS = (
    "validate_unity_project",
    "plan_unity_project",
    "plan_unity_generation",
    "generate_unity_project",
    "recover_unity_generation",
)
RECOVERY = "grea.features.project.recovery"
DEVELOPMENT = "grea.features.project.development"


def declared_commands():
    from grea.features.adapters import core_commands, helper_commands, stage_commands

    yield from core_commands("project", OPERATIONS)
    yield from helper_commands("project", HELPERS)
    if RECOVERY:
        yield from stage_commands("project", RECOVERY, "recovery")
    if DEVELOPMENT:
        yield from stage_commands("project", DEVELOPMENT, "development")
    from .unity_minigame import command as import_command
    yield import_command()
    from .laya_game import command as laya_command
    yield laya_command()
    from .merge_check import command as merge_check_command
    yield merge_check_command()
    from .merge_gate import command as merge_gate_command
    yield merge_gate_command()
    from .compile_check import command as compile_check_command
    yield compile_check_command()
    from .rename_check import command as rename_check_command
    yield rename_check_command()
    from .hand_over import command as hand_over_command
    yield hand_over_command()
    from .scene_check import command as scene_check_command
    yield scene_check_command()
