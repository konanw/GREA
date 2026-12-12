"""Layered import rules for src/grea (remediation plan §3.1, step A0).

Every ``grea.*`` import, including imports deferred inside functions, is
classified by the layer of the importing and the imported module.  Imports that
break the rules below are allowed only when they are listed in
``tests/architecture/layering-allowlist.json``.  The allowlist may only shrink: a listed
edge that no longer exists fails the test so the entry is removed in the same
change that fixes it.
"""

import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src"
ALLOWLIST = Path(__file__).with_name("layering-allowlist.json")

# Root modules that implement core operations behind CONTRACTS.  They sit at the
# same level as recovery/development and may use only contracts and kernel.
CORE = {
    "artifacts", "authoring_output", "brand_assets", "case_hashing", "case_revisions", "cases",
    "unity_generation", "unity_projects", "workflows", "providers", "registry",
    "runner", "unity_framework_audit", "unity_project_files", "case_store",
}
INTERFACE = {"cli", "mcp_server", "application", "commands", "interface"}
COMPAT = {"compat", "tools", "integrations", "modules", "binary_provider"}
KERNEL = {"kernel", "host", "common"}

# layer -> layers it may import (besides itself)
ALLOWED = {
    "interface": {"compat", "features", "recovery", "development", "core", "contracts", "kernel", "package"},
    "compat": {"interface", "features", "recovery", "development", "core", "contracts", "kernel", "package"},
    "features": {"recovery", "development", "core", "contracts", "kernel", "package"},
    "recovery": {"contracts", "kernel", "package"},
    "development": {"contracts", "kernel", "package"},
    "core": {"contracts", "kernel", "package"},
    "contracts": {"kernel", "package"},
    "kernel": {"package"},
    "package": set(),
}


def layer(module):
    parts = module.split(".")
    if parts == ["grea"]:
        return "package"
    head = parts[1]
    if head in ("recovery", "development") and len(parts) > 2 and parts[2] == "cli":
        return "compat"
    if head == "commands":
        return "contracts" if len(parts) > 2 and parts[2] in ("model", "result") else "interface"
    if head == "contracts" or head.endswith("_contracts"):
        return "contracts"
    for name, members in (("interface", INTERFACE), ("compat", COMPAT), ("kernel", KERNEL), ("core", CORE)):
        if head in members:
            return name
    if head in ("recovery", "development", "features"):
        return head
    raise AssertionError(f"Unclassified module {module}; add it to a layer in tests/architecture/test_layering.py")


def module_name(path):
    parts = list(path.relative_to(SOURCE).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def imports():
    """Yield (importer, imported) for every grea import in src/grea."""
    for path in sorted((SOURCE / "grea").rglob("*.py")):
        importer = module_name(path)
        package = importer.split(".") if path.name == "__init__.py" else importer.split(".")[:-1]
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] == "grea":
                        yield importer, alias.name
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = package[: len(package) - node.level + 1]
                    target = ".".join(base + ([node.module] if node.module else []))
                else:
                    target = node.module or ""
                if target.split(".")[0] != "grea":
                    continue
                if node.module is None or target == "grea":
                    # ``from . import x`` / ``from grea import x``: each name may be a submodule.
                    for alias in node.names:
                        candidate = target + "." + alias.name
                        yield importer, candidate if _exists(candidate) else target
                else:
                    yield importer, target


def _exists(module):
    path = SOURCE.joinpath(*module.split("."))
    return path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()


def violations():
    found = set()
    for importer, imported in imports():
        source, target = layer(importer), layer(imported)
        if source != target and target not in ALLOWED[source]:
            found.add((importer, imported))
    return found


def private_imports():
    """Cross-package ``from x import _name`` edges between top-level packages."""
    found = set()
    for path in sorted((SOURCE / "grea").rglob("*.py")):
        importer = module_name(path)
        package = importer.split(".") if path.name == "__init__.py" else importer.split(".")[:-1]
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.level:
                target = ".".join(package[: len(package) - node.level + 1] + ([node.module] if node.module else []))
            else:
                target = node.module or ""
            if target.split(".")[:2] == importer.split(".")[:2] or target.split(".")[0] != "grea":
                continue
            for alias in node.names:
                if alias.name.startswith("_") and not alias.name.startswith("__"):
                    found.add((importer, target, alias.name))
    return found


class LayeringTests(unittest.TestCase):
    def setUp(self):
        self.allow = json.loads(ALLOWLIST.read_text(encoding="utf-8"))

    def test_imports_follow_layer_rules(self):
        actual = violations()
        allowed = {tuple(edge) for edge in self.allow["layerViolations"]}
        self.assertEqual(sorted(actual - allowed), [], "New layering violation; see tests/architecture/test_layering.py")
        self.assertEqual(sorted(allowed - actual), [], "Fixed violation still allowlisted; remove it")

    def test_cross_package_private_names_only_shrink(self):
        actual = private_imports()
        allowed = {tuple(edge) for edge in self.allow["privateImports"]}
        self.assertEqual(sorted(actual - allowed), [], "New cross-package private import")
        self.assertEqual(sorted(allowed - actual), [], "Fixed private import still allowlisted; remove it")

    def test_core_root_modules_have_no_import_cycles(self):
        """Deferred imports included: a cycle among core root modules is a design smell, not a workaround."""
        edges = {}
        for importer, imported in imports():
            a, b = importer.split("."), imported.split(".")
            if len(a) == 2 and len(b) >= 2 and a[1] in CORE and b[1] in CORE and a[1] != b[1]:
                edges.setdefault(a[1], set()).add(b[1])

        def reaches(start, goal, seen=()):
            return any(n == goal or (n not in seen and reaches(n, goal, (*seen, n))) for n in edges.get(start, ()))

        self.assertEqual(sorted(m for m in edges if reaches(m, m)), [])

    def test_every_module_has_a_layer(self):
        for path in (SOURCE / "grea").rglob("*.py"):
            layer(module_name(path))


def write_allowlist():
    """Regenerate the allowlist (maintainers only, after removing violations)."""
    document = {
        "comment": "Existing violations of tests/test_layering.py rules. Entries may only be removed.",
        "layerViolations": sorted(list(edge) for edge in violations()),
        "privateImports": sorted(list(edge) for edge in private_imports()),
    }
    ALLOWLIST.write_text(json.dumps(document, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write_allowlist()
