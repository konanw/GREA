"""Command ownership for the config feature."""

HELPERS = (
    "export_config_tables",
    "unity_config_candidate",
    "config_preflight",
    "operations_preview",
    "compatibility_plan",
)
OPERATIONS = ()
RECOVERY = "grea.features.config.recovery"
DEVELOPMENT = "grea.features.config.development"


def declared_commands():
    from grea.features.adapters import core_commands, helper_commands, stage_commands

    yield from core_commands("config", OPERATIONS)
    yield from helper_commands("config", HELPERS)
    if RECOVERY:
        yield from stage_commands("config", RECOVERY, "recovery")
    if DEVELOPMENT:
        yield from stage_commands("config", DEVELOPMENT, "development")
    from .binary_tables import command as binary_tables_command
    yield binary_tables_command()
    from .table_runtime import command as table_runtime_command
    yield table_runtime_command()
    from .verify_tables import command as verify_tables_command
    yield verify_tables_command()
    from .organize_tables import command as organize_tables_command
    yield organize_tables_command()

    from .reference_audit import command as reference_audit_command
    yield reference_audit_command()
    from .unity_data import command as unity_data_command
    yield unity_data_command()
