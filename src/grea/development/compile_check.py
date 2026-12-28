"""Compile a Unity project's own C# without starting Unity, with the settings Unity used the last time.

Unity leaves the arguments of every assembly in Library/Bee. The same compiler is run again on the sources that are there
now, into a temporary folder. References that were added to an .asmdef since then are followed as well. What Unity alone
can work out, such as a new assembly or a new package, is reported as not checked and never as passed."""
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json

CONTRACT = "grea-compile-check/1"
ERROR = re.compile(r"^(?P<file>.+?)\((?P<line>\d+),(?P<column>\d+)\): error (?P<code>\w+): (?P<text>.*)$")
BARE = re.compile(r"^error (?P<code>\w+): (?P<text>.*)$")
REFERENCE = re.compile(r'^-r:"(.+)"$')
# Where the results go, and what only costs time here.
DROPPED = ("-out:", "-refout:", "/debug", "/deterministic", "-warnaserror")
SHOWN = 100
WORKERS = 4
MOST_BYTES = 256 * 1024 ** 2
FIRST_PASS = ("Plugins", "Standard Assets", "Pro Standard Assets")


def _hidden(name):
    return name.startswith(".") or name.endswith("~") or name.lower() == "cvs"


def _context(library, player):
    """The newest record of a compilation: ``(record, folder with the .rsp files, time)``."""
    found = []
    for path in (library / "Library/Bee").glob("*-inputdata.json"):
        folder = library / "Library/Bee/artifacts" / (path.name.removesuffix("-inputdata.json") + ".dag")
        if folder.is_dir():
            data = next((value for key, value in load(read(path, MOST_BYTES), max_nodes=20_000_000).items() if key.endswith("ScriptCompilationData")), None)
            if data and ("Player" in str(data.get("OutputDirectory"))) == player:
                found.append((path.stat().st_mtime, data, folder))
    if not found:
        fail("COMPILE_CHECK_CONTEXT", str(library / "Library/Bee"),
             "Unity has not " + ("built a player from" if player else "compiled") + " this project here. Do that once, or name a copy where it was done with --library", "blocked")
    when, data, folder = max(found, key=lambda row: row[0])
    return data, folder, when


def _compiler(data):
    roslyn, runtime = Path(data["DotnetRoslynPath"]), Path(data["DotnetRuntimePath"])
    csc = next((path for path in (roslyn / "bincore/csc.dll", roslyn / "csc.dll") if path.is_file()), None)
    dotnet = next((path for name in ("dotnet", "dotnet.exe") if (path := runtime / name).is_file()), None)
    if not (csc and dotnet):
        fail("COMPILE_CHECK_EDITOR", str(roslyn), "The Unity Editor that compiled this project is no longer there; open the project with an installed one", "blocked")
    return [str(dotnet), str(csc)]


def survey(project):
    """``({assembly: (.asmdef or None, document)}, {assembly: sources})`` of everything that lies in the project itself."""
    declared, guids, folders, found = {}, {}, {}, []
    for root in ("Assets", "Packages"):
        for folder, names, files in os.walk(project / root):
            names[:] = sorted(name for name in names if not _hidden(name))
            here = Path(folder)
            found += [here / name for name in sorted(files) if name.endswith(".cs") and not name.startswith(".")]
            for name in files:
                if name.endswith((".asmdef", ".asmref")):
                    folders[here] = here / name
    for path in folders.values():
        if path.suffix == ".asmdef":
            document = json.loads(path.read_text(encoding="utf-8-sig"))
            declared[document["name"]] = path, document
            meta = path.with_name(path.name + ".meta")
            if meta.is_file() and (guid := re.search(r"^guid: (\w+)", meta.read_text(encoding="utf-8", errors="replace"), re.M)):
                guids["GUID:" + guid[1]] = document["name"]
    owner = {}
    for folder, path in folders.items():
        name = json.loads(path.read_text(encoding="utf-8-sig"))["name" if path.suffix == ".asmdef" else "reference"]
        owner[folder] = guids.get(name, name)
    sources = defaultdict(list)
    for path in found:
        name = next((owner[parent] for parent in path.parents if parent in owner), None)
        if name is None:
            parts = path.relative_to(project).parts
            if parts[0] != "Assets":
                continue  # Unity ignores scripts of a package that belong to no assembly
            name = "Assembly-CSharp" + ("-Editor" if "Editor" in parts[1:-1] else "") + ("-firstpass" if parts[1] in FIRST_PASS else "")
        sources[name].append(path)
    return declared, guids, dict(sources)


class Job:
    def __init__(self, name, lines, project, library, out, own, extra):
        self.name, self.needs, self.arguments = name, [], []
        linked = set()
        for line in lines:
            reference = REFERENCE.match(line)
            if reference:
                target = re.sub(r"(\.ref)?\.dll$", "", reference[1].rpartition("/")[2])
                linked.add(target)
                if target in own:
                    self._link(target, out)
                else:
                    self.arguments.append(f'-r:"{_place(reference[1], project, library)}"')
            elif line.startswith(("-analyzer:", "/additionalfile:", "/analyzerconfig:", "/ruleset:")) and '"' in line:
                option, _, path = line.partition(":")
                self.arguments.append(f'{option}:"{_place(path.strip(chr(34)), project, library)}"')
            elif line and not line.startswith(('"', "@", *DROPPED)):
                self.arguments.append(line)
        for target, path in extra.items():
            if target not in linked:
                if target in own:
                    self._link(target, out)
                else:
                    self.arguments.append(f'-r:"{path}"')

    def _link(self, target, out):
        self.needs.append(target)
        self.arguments.append(f'-r:"{out / target}.dll"')


def _place(path, project, library):
    """An argument's path. Those of Library lie where Unity compiled; plug-ins of the project itself in the project."""
    if Path(path).is_absolute():
        return path
    here = project / path
    return (here if not path.startswith("Library/") and here.exists() else library / path).as_posix()


def _run(compiler, out, job, sources, project):
    script = out / f"{job.name}.rsp"
    # Analyzers only give advice and are skipped. Source generators run: code may use what they write.
    script.write_text("\n".join([*job.arguments, "-warn:0", "-skipanalyzers+", f'-out:"{(out / job.name).as_posix()}.dll"', *(f'"{path.as_posix()}"' for path in sources)]), encoding="utf-8", newline="\n")
    try:
        done = subprocess.run([*compiler, "/noconfig", f"@{script}"], cwd=project, stdin=subprocess.DEVNULL, capture_output=True, timeout=900,
                              env={**os.environ, "DOTNET_CLI_UI_LANGUAGE": "en", "DOTNET_NOLOGO": "1"})
    except (OSError, subprocess.TimeoutExpired) as error:
        return [dict(assembly=job.name, file=None, line=None, column=None, code="COMPILER", text=str(error)[:300])]
    said, problems = (done.stdout + done.stderr).decode("utf-8", "replace"), {}
    for line in said.splitlines():
        if hit := ERROR.match(line):
            path = Path(hit["file"])
            name = path.relative_to(project).as_posix() if path.is_relative_to(project) else hit["file"]
            row = dict(assembly=job.name, file=name, line=int(hit["line"]), column=int(hit["column"]), code=hit["code"], text=hit["text"])
        elif hit := BARE.match(line):
            row = dict(assembly=job.name, file=None, line=None, column=None, code=hit["code"], text=hit["text"])
        else:
            continue
        problems[json.dumps(row, sort_keys=True)] = row
    if done.returncode and not problems:
        problems["?"] = dict(assembly=job.name, file=None, line=None, column=None, code="COMPILER", text=said.strip()[-500:] or f"exit code {done.returncode}")
    return list(problems.values())


def _libraries(project, folder, names, wanted):
    """``{file name: path}`` of the compiled libraries an .asmdef may name: those Unity used, then those in the project."""
    found = {}
    for name in sorted(names):
        for line in (folder / f"{name}.rsp").read_text(encoding="utf-8-sig").splitlines():
            if hit := REFERENCE.match(line):
                found.setdefault(hit[1].rpartition("/")[2], hit[1])
    if wanted - found.keys():
        for root in ("Assets", "Packages"):
            for path in (project / root).rglob("*.dll"):
                if path.name in wanted and not any(map(_hidden, path.relative_to(project).parts)):
                    found.setdefault(path.name, path.as_posix())
    return found


def _plan(project, library, data, folder, when, out, player):
    declared, guids, sources = survey(project)
    known = {row["Name"] for row in data["Assemblies"]}
    own = {name for name in sources if name in known and (folder / f"{name}.rsp").is_file()}
    explicit = {name: document.get("precompiledReferences", ()) if document.get("overrideReferences") else () for name, (_, document) in declared.items()}
    libraries = _libraries(project, folder, own, {file for name in own for file in explicit.get(name, ())})
    jobs, unknown, left_out = {}, [], []
    for name, files in sorted(sources.items()):
        document = declared[name][1] if name in declared else {}
        if name not in own:
            limited = any(document.get(key) for key in ("defineConstraints", "includePlatforms", "excludePlatforms"))
            only_editor = name.startswith("Assembly-CSharp-Editor") or document.get("includePlatforms") == ["Editor"]
            if player and only_editor or limited and _seen(declared[name][0], project, library, when):
                left_out.append(name)
            else:
                unknown.append(dict(assembly=name, files=len(files), reason="Unity has not compiled this assembly here yet; open the project once"))
            continue
        extra = {}
        for target in (guids.get(row, row) for row in document.get("references", ())):
            built = folder / f"{target}.ref.dll"
            if target in own or built.is_file():
                extra[target] = built.as_posix()
        for file in explicit.get(name, ()):
            if file in libraries:
                extra[file.removesuffix(".dll")] = _place(libraries[file], project, library)
        lines = (folder / f"{name}.rsp").read_text(encoding="utf-8-sig").splitlines()
        jobs[name] = Job(name, lines, project, library, out, own - {name}, extra)
    if not _seen(project / "Packages/manifest.json", project, library, when):
        unknown.append(dict(assembly=None, files=0, reason="Packages/manifest.json changed since Unity compiled; code that uses a new package cannot be judged. Open the project once"))
    return jobs, sources, unknown, left_out


def _seen(path, project, library, when):
    """Whether Unity knew this file as it is now. A fresh checkout has new times, so another copy is compared by content."""
    if library == project:
        return not path.is_file() or path.stat().st_mtime <= when
    other = library / path.relative_to(project)
    if not (path.is_file() and other.is_file()):
        return path.is_file() == other.is_file()
    return other.stat().st_mtime <= when and json.loads(path.read_text(encoding="utf-8-sig")) == json.loads(other.read_text(encoding="utf-8-sig"))


def check(project, *, library=None, player=False, output=None):
    project = safe(project)
    if not (project / "Assets").is_dir():
        fail("COMPILE_CHECK_PROJECT", str(project), "Expected a Unity project with an Assets folder")
    library = safe(library) if library else project
    began = time.monotonic()
    data, folder, when = _context(library, player)
    compiler = _compiler(data)
    report = new_output(output, [project]) if output else None
    errors, failed, waiting = [], set(), {}
    with tempfile.TemporaryDirectory(prefix="grea-compile-check-", ignore_cleanup_errors=True) as place, ThreadPoolExecutor(WORKERS) as pool:
        out = Path(place).resolve()
        jobs, sources, unknown, left_out = _plan(project, library, data, folder, when, out, player)
        left, running, done = dict(jobs), {}, set()
        while left or running:
            for name in [name for name, job in left.items() if done.issuperset(job.needs)]:
                job = left.pop(name)
                if broken := sorted(failed.intersection(job.needs)):
                    waiting[name] = broken  # its errors would only repeat theirs
                    failed.add(name)
                    done.add(name)
                else:
                    running[pool.submit(_run, compiler, out, job, sources[name], project)] = name
            if not running:
                if left and not any(done.issuperset(job.needs) for job in left.values()):
                    fail("COMPILE_CHECK_CYCLE", ", ".join(sorted(left)), "These assemblies refer to each other in a circle")
                continue
            for task in wait(running, return_when=FIRST_COMPLETED).done:
                name = running.pop(task)
                done.add(name)
                if found := task.result():
                    errors += found
                    failed.add(name)
    skipped = [dict(assembly=name, needs=needs) for name, needs in sorted(waiting.items())]
    errors.sort(key=lambda row: (row["assembly"], row["file"] or "", row["line"] or 0, row["column"] or 0))
    result = dict(status="partial" if errors or unknown else "ok", outcome="errors" if errors else "incomplete" if unknown else "clean", project=str(project),
                  target="player" if player else "editor", compiled=len(jobs) - len(failed), errorCount=len(errors), notCompiled=skipped, notChecked=unknown, leftOut=left_out,
                  compiledByUnity=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)), seconds=round(time.monotonic() - began, 1), errors=errors[:SHOWN])
    if report:
        write_json(report / "compile-check.json", dict(result, contract=CONTRACT, errors=errors))
        result["report"] = str(report / "compile-check.json")
    return result
