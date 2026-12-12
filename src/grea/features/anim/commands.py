"""Command ownership for the anim feature."""

HELPERS = ()
OPERATIONS = ()
RECOVERY = None
DEVELOPMENT = "grea.features.anim.development"


def declared_commands():
    from grea.features.adapters import core_commands, helper_commands, stage_commands

    yield from core_commands("anim", OPERATIONS)
    yield from helper_commands("anim", HELPERS)
    if RECOVERY:
        yield from stage_commands("anim", RECOVERY, "recovery")
    if DEVELOPMENT:
        yield from stage_commands("anim", DEVELOPMENT, "development")
