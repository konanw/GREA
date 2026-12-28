"""Read the plan of a reimplementation and find the files it names."""

from fnmatch import fnmatchcase
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.port import PLAN_DOCUMENT
from grea.kernel.errors import fail
from grea.kernel.io import inside, load, read, safe, sha

MEGABYTE = 1024 * 1024


def document(path, schema, code, size=16 * MEGABYTE):
    value = load(read(path, size))
    error = next(Draft202012Validator(schema).iter_errors(value), None)
    if error:
        fail(code, f"{path} {error.json_path}", error.message[:500])
    return value


class Plan:
    def __init__(self, path):
        self.path = safe(path)
        self.data = document(self.path, PLAN_DOCUMENT, "PORT_PLAN")
        self.folder = self.path.parent
        self.project = safe(self.folder / self.data["project"])
        self.systems, self.pilots = self.data["systems"], self.data["pilots"]
        self.rules, self.compare = self.data.get("rules", {}), self.data.get("compare", {})
        if not self.project.is_dir():
            fail("PORT_PROJECT", str(self.project), "The Unity project of the plan does not exist")
        for name in self.pilots:
            if self.systems.get(name, {}).get("phase") in (None, "later", "out"):
                fail("PORT_PILOT", name, "A pilot must be a planned system")
        for name, system in self.systems.items():
            if system["phase"] in ("later", "out") and not system.get("reason"):
                fail("PORT_SCOPE", name, "A postponed or dropped system needs a reason")
            for other in system.get("dependsOn", []):
                if other not in self.systems or other == name:
                    fail("PORT_DEPENDENCY", name, f"Unknown system {other}")

        self.versions, owner = {}, {}
        for version in self.data.get("versions", []):
            if version["id"] in self.versions:
                fail("PORT_VERSION", version["id"], "Two versions have the same id")
            self.versions[version["id"]] = version
            for name in version["systems"]:
                if self.systems.get(name, {}).get("phase") in (None, "later", "out"):
                    fail("PORT_VERSION", version["id"], f"{name} is not a planned system")
                if name in owner:
                    fail("PORT_VERSION", version["id"], f"{name} already belongs to {owner[name]}")
                owner[name] = version["id"]

    def system(self, name):
        if name not in self.systems:
            fail("PORT_SYSTEM", str(name), "Not in the plan. Known: " + ", ".join(sorted(self.systems))[:500])
        return self.systems[name]

    def beside(self, relative):
        """A specification or scenario, relative to the plan."""
        return inside(self.folder, relative)

    def in_project(self, relative):
        return inside(self.project, relative)

    def code(self, name):
        """C# files of the new code of one system, by their path in the project."""
        found = {}
        for entry in self.system(name).get("code", []):
            path = self.in_project(entry)
            for file in ([path] if path.is_file() else sorted(path.rglob("*.cs")) if path.is_dir() else []):
                found[file.relative_to(self.project).as_posix()] = file
        return found

    def digest(self, name):
        """One value for the new code of a system together with its Prefabs: a change of either makes an earlier result old."""
        files = dict(self.code(name))
        for entry in self.system(name).get("prefabs", {}):
            path = self.in_project(entry)
            if path.is_file():
                files[entry] = path
        if not files:
            return None
        return sha("".join(f"{key} {sha(read(path, 256 * MEGABYTE))}\n" for key, path in sorted(files.items())).encode())


def matches(value, patterns):
    return any(fnmatchcase(value, pattern) for pattern in patterns)
