"""The only place that spells retired product and repository names.

GREA once bridged two external repositories; their code now lives in
``grea.recovery`` and ``grea.development``.  Artifacts written by earlier
versions (plans, receipts, candidate manifests, files adopted into Unity and
Creator projects) still carry the old spellings.  New output never uses them:
readers accept them only through the tables and helpers below, and
``tests/architecture/test_neutral_names.py`` rejects the old spellings anywhere
else in current sources.
"""
import re

_OLD_DEVELOPMENT = "bea" + "ver"
_OLD_RECOVERY = "mon" + "key"

# Retired bridge tool IDs -> what to use instead.
RETIRED_TOOLS = {
    _OLD_DEVELOPMENT: "Use the module commands: grea project|prefab|code|qa|build ... (see grea commands).",
    _OLD_RECOVERY: "Use the module commands: grea source|asset|prefab|code ... (see grea commands).",
    _OLD_RECOVERY + "_bridge": "Use grea source handoff / grea prefab intake-plan.",
    _OLD_RECOVERY + "_pipeline": "Use grea source convert and the recovery module commands.",
    _OLD_DEVELOPMENT + "_pipeline": "Use grea project and the development module commands.",
    "grea_modules": "Module wheels are no longer distributed; all modules are built into GREA.",
}

# ---------------------------------------------------------------- contract IDs
# Versioned contract identifiers written by earlier versions map to the current
# spelling: "<old development>-x/N" -> "grea-development-x/N" and
# "<old recovery>-x/N" -> "grea-recovery-x/N".  Historical project-layout
# versions are not contracts of current writers and keep their own spelling.
_CONTRACT = re.compile(r"\A(" + _OLD_DEVELOPMENT + "|" + _OLD_RECOVERY + r")-([a-z0-9][a-z0-9._-]*/[0-9][0-9.]*)\Z")
_KEEP = re.compile(r"\A" + _OLD_RECOVERY + r"-project/")


def current_contract(value):
    """Return the current spelling of a legacy contract identifier (other values unchanged)."""
    if not isinstance(value, str) or _KEEP.match(value):
        return value
    match = _CONTRACT.match(value)
    if not match:
        return value
    prefix = "grea-development-" if match.group(1) == _OLD_DEVELOPMENT else "grea-recovery-"
    return prefix + match.group(2)


def normalize(document):
    """Rewrite legacy contract identifiers inside a parsed JSON document, in place where possible."""
    if isinstance(document, dict):
        for key, value in document.items():
            document[key] = normalize(value)
        return document
    if isinstance(document, list):
        for index, value in enumerate(document):
            document[index] = normalize(value)
        return document
    return current_contract(document)


# --------------------------------------------------------- project layouts
# Layout identifiers of candidates written before grea-project-layout/2.3.0.
LAYOUT_V2 = _OLD_RECOVERY + "-project/2.0.0"
LAYOUT_PARTITION = _OLD_RECOVERY + "-project/1.1.0"
LAYOUT_PREVIOUS = _OLD_RECOVERY + "-project/1.0.0"
DEFAULT_NAMESPACE = _OLD_RECOVERY + "-project"  # namespace recorded by earlier candidates

# Unity conversion files: the names used inside Assets/Game/Editor/Conversion
# by layouts up to grea-project-layout/2.2.0, and the older Assets/<Old>/Editor tree.
_OLD_RECOVERY_TITLE = _OLD_RECOVERY.capitalize()
UNITY_CONVERSION_NAMES = {
    "importer": _OLD_RECOVERY_TITLE + "Importer.cs",
    "numericCode": _OLD_RECOVERY_TITLE + "NumericCode.cs",
    "prefabInstances": _OLD_RECOVERY_TITLE + "PrefabInstances.cs",
    "dynamicUi": _OLD_RECOVERY_TITLE + "DynamicUi.cs",
}
UNITY_EDITOR_ROOT = "Assets/" + _OLD_RECOVERY_TITLE + "/Editor"
UNITY_LEGACY_FILES = {
    "importPlan": UNITY_EDITOR_ROOT + "/import-plan.json",
    "importer": UNITY_EDITOR_ROOT + "/" + UNITY_CONVERSION_NAMES["importer"],
    "numericCode": UNITY_EDITOR_ROOT + "/" + UNITY_CONVERSION_NAMES["numericCode"],
    "prefabInstances": UNITY_EDITOR_ROOT + "/" + UNITY_CONVERSION_NAMES["prefabInstances"],
    "dynamicUi": UNITY_EDITOR_ROOT + "/UnityDynamicUi.cs",
    "previewView": "Assets/Generated/Views/" + _OLD_RECOVERY_TITLE + "CandidateView.cs",
}
# Creator conversion extension folder of earlier candidates.
CREATOR_CONVERSION = "extensions/" + _OLD_RECOVERY + "-import"

# ------------------------------------------------------ persisted state paths
# State written into target projects by earlier versions; read when the
# current path is absent.
STATE_PATHS = {
    ".grea-development/adoption/state.json": "." + _OLD_DEVELOPMENT + "/adoption/state.json",
    ".grea-development/project.json": "." + _OLD_DEVELOPMENT + "/project.json",
    ".grea-recovery/adoption/state.json": "." + _OLD_RECOVERY + "/adoption/state.json",
    ".grea-recovery": "." + _OLD_RECOVERY,
    ".grea-recovery/outputs.json": "." + _OLD_RECOVERY + "/outputs.json",
}

# Persistent intake-bindings bridge adopted into Unity projects by earlier versions.
_OLD_DEVELOPMENT_TITLE = _OLD_DEVELOPMENT.capitalize()
BINDINGS_BRIDGE_ROOT = "Assets/" + _OLD_DEVELOPMENT_TITLE + "IntakeBindings"
BINDINGS_BRIDGE_ASSEMBLY = _OLD_DEVELOPMENT_TITLE + ".IntakeBindings"
# Temporary Editor helper folders of earlier versions (left-over detection only).
HELPER_ROOTS = tuple("Assets/" + _OLD_DEVELOPMENT_TITLE + name for name in (
    "Tools", "Adoption", "BatchTools", "IntakeTools", "IntakeBindingTools", "ReadbackTools", "UIInspection")) + (
    "Assets/" + _OLD_RECOVERY_TITLE + "Adoption", "Assets/" + _OLD_RECOVERY_TITLE + "RecoveryVerification")


def existing(root, current, legacy):
    """Path of persisted project state: the current spelling unless only the legacy one exists."""
    current_path, legacy_path = root / current, root / legacy
    return legacy_path if not current_path.exists() and legacy_path.exists() else current_path

# ------------------------------------------------------------ identity salts
# Deterministic asset GUIDs (uuid5) of earlier and current versions are seeded
# with this word; changing it would re-key every generated asset in adopted
# projects, so it is kept byte-for-byte.
IDENTITY_SALT = _OLD_RECOVERY
# Namespace prefix of intake-batch candidates; it seeds their asset identities.
INTAKE_BATCH_NAMESPACE = _OLD_DEVELOPMENT + "-intake-batch/"


def with_legacy_environment(env):
    """Also export GREA_RECOVERY_*/GREA_DEVELOPMENT_* job variables under the names that
    Editor scripts inside candidates generated by earlier versions read."""
    aliases = {}
    for key, value in env.items():
        for current, old in (("GREA_RECOVERY_", _OLD_RECOVERY.upper() + "_"), ("GREA_DEVELOPMENT_", _OLD_DEVELOPMENT.upper() + "_")):
            if key.startswith(current):
                aliases.setdefault(old + key[len(current):], value)
    return {**aliases, **env}

# Marker that Creator execution helpers of earlier candidates carry.
LEGACY_EXECUTE_MARKER = _OLD_RECOVERY.upper() + "_NATIVE_EXECUTE"


# ------------------------------------------------------- retired module names
# The analysis module was named "research" up to 2.1. Old command lines, tool IDs and schema files keep working;
# catalogs, guides and skills name only the current spelling.
RETIRED_MODULES = {"research": "analyze"}
# Actions whose name changed with the module; every other action keeps its name.
RETIRED_ACTIONS = {("research", "research-report"): "evidence-report"}
# Schema files exported under an earlier name, kept as identical copies for readers that name the file.
RETIRED_SCHEMAS = {"research-input.schema.json": "analysis-evidence-input.schema.json"}
# Output files of earlier versions that readers still accept.
RETIRED_OUTPUTS = {"research.json": "evidence.json"}



# ------------------------------------------------------- server framework
# Up to 2.1 the Go server framework was a module of its own name, copied into each project as a hash-locked
# folder that go.mod pointed at. `grea server framework-sync` still recognizes such projects and migrates them.
SERVER_FRAMEWORK_MODULE = "grea.dev/server"
SERVER_FRAMEWORK_COPY = "third_party/grea-server"
SERVER_FRAMEWORK_LOCK = "grea-server.lock.json"
