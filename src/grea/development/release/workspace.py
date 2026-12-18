"""Copy a Unity project for one build and identify every file the build can read.

The build runs in the copy because switching the platform and building both rewrite ProjectSettings. The inventory is
taken from the copy, so it describes what was really built, whatever happens to the project meanwhile.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, safe, sha
from grea.kernel.output_limits import BUILD_FILE_BYTES, digest_file

from ..unity import VERSION

ROOTS = ("Assets", "Packages", "ProjectSettings")
IGNORED = (".DS_Store",)
LFS = b"version https://git-lfs.github.com/spec/"


def unity_project(path):
    project = safe(path)
    marker = project / "ProjectSettings/ProjectVersion.txt"
    if not marker.is_file() or not all((project / name).is_dir() for name in ROOTS):
        fail("RELEASE_PROJECT", project, "这不是 Unity 工程目录，需要有 Assets、Packages 和 ProjectSettings。")
    version = marker.read_text(encoding="utf-8").splitlines()[0].partition(":")[2].strip()
    if version != VERSION:
        fail("RELEASE_UNITY_VERSION", project, f"工程使用 Unity {version}，目前只支持 {VERSION}。")
    return project


def inputs(project, extra):
    """Every file below the copied folders; refuses what would make the copy differ from what Unity reads."""
    files = []
    for name in (*ROOTS, *extra):
        place = project / name
        if place.is_file() and not place.is_symlink():
            files.append(place)
            continue
        if not place.is_dir():
            fail("RELEASE_INPUT_MISSING", name, "配置里的 extraInputs 不存在。")
        for folder, folders, names in os.walk(place):
            for item in [*folders, *names]:
                if (Path(folder) / item).is_symlink():
                    fail("RELEASE_SYMLINK", Path(folder) / item, "构建输入里有符号链接，无法保证副本内容一致。")
            files.extend(Path(folder) / item for item in names if item not in IGNORED)
    return sorted(files, key=lambda path: path.relative_to(project).as_posix())


def check(project, extra):
    """Problems that would otherwise surface hours later, inside Unity or as a broken game."""
    for name in extra:
        place = Path(name)
        if place.is_absolute() or ".." in place.parts or place.parts[0] in (*ROOTS, "Library", "Temp", "Logs"):
            fail("RELEASE_INPUT_PATH", name, "extraInputs 只能写工程内、三个标准目录以外的相对路径。")
        if any(place != Path(other) and place.is_relative_to(other) for other in extra) or extra.count(name) > 1:
            fail("RELEASE_INPUT_PATH", name, "extraInputs 里有重复或互相包含的路径。")
    pointers = []
    for path in inputs(project, extra):
        if path.stat().st_size < 1024:
            with path.open("rb") as stream:
                if stream.read(len(LFS)) == LFS:
                    pointers.append(path.relative_to(project).as_posix())
    if pointers:
        fail("RELEASE_LFS_POINTER", pointers[0], f"{len(pointers)} 个文件只有 LFS 指针，没有真实内容。先运行 git lfs pull。")
    manifest = load(read(project / "Packages/manifest.json"))
    for name, source in manifest.get("dependencies", {}).items():
        if str(source).startswith("file:"):
            target = (project / "Packages" / source[5:]).resolve()
            if not target.is_relative_to(project / "Packages"):
                fail("RELEASE_LOCAL_PACKAGE", name, "依赖包指向工程外的本地目录，副本里找不到它。请放进 Packages 或改用固定版本。")


def git(project, *arguments):
    try:
        done = subprocess.run(["git", "-C", str(project), *arguments], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def revision(project, extra):
    """The commit the inputs come from, and whether they differ from it. Null when the project is not versioned."""
    places = ["--", *ROOTS, *extra]
    commit, tracked = git(project, "rev-parse", "HEAD"), git(project, "ls-files", "-z", *places)
    if not commit or not tracked:
        return dict(commit=None, dirty=None, ignoredInputs=None)
    status = git(project, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching", *places)
    if status is None:
        fail("RELEASE_GIT_STATUS", project, "读取 Git 状态失败，无法确认源码是否有未提交的改动。")
    rows = [row for row in status.decode("utf-8", "surrogateescape").split("\0") if row]
    ignored = [row for row in rows if row.startswith("!! ") and Path(row[3:]).name not in IGNORED]
    return dict(commit=commit.decode().strip(), dirty=any(not row.startswith("!! ") for row in rows), ignoredInputs=len(ignored))


def clone(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    # On APFS the copy shares its blocks with the project until either side changes.
    if sys.platform == "darwin" and subprocess.run(["cp", "-cR", str(source), str(target)], stderr=subprocess.DEVNULL).returncode == 0:
        return
    if source.is_file():
        shutil.copy2(source, target)
    else:
        shutil.copytree(source, target, dirs_exist_ok=True)


def prepare(project, workspace, extra, reuse_library):
    """Create the copy and return its revision and file inventory."""
    if reuse_library:
        from ..adoption import native_lock

        native_lock(project)  # A Library that an open Editor is writing cannot be copied consistently.
        if not (project / "Library").is_dir():
            fail("RELEASE_LIBRARY_MISSING", project, "工程没有 Library，不能使用 --reuse-library。")
    before = revision(project, extra)
    for name in (*ROOTS, *extra, *(("Library",) if reuse_library else ())):
        clone(project / name, workspace / name)
    after = revision(project, extra)
    if before["commit"] != after["commit"]:
        fail("RELEASE_SOURCE_MOVED", project, "复制过程中工程切换了提交，请重试。")
    rows = [dict(path=path.relative_to(workspace).as_posix(), bytes=path.stat().st_size,
                 sha256=digest_file(path, max_bytes=BUILD_FILE_BYTES)) for path in inputs(workspace, extra)]
    return dict(after, dirty=None if after["dirty"] is None else before["dirty"] or after["dirty"],
                inputsSha256=sha(encoded(rows)), inputFiles=len(rows)), rows


def enabled_scenes(project):
    """Scenes of the project's build settings, read without starting Unity."""
    path = project / "ProjectSettings/EditorBuildSettings.asset"
    scenes, enabled = [], False
    for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        key, _, value = line.strip().removeprefix("- ").partition(": ")
        if key == "enabled":
            enabled = value.strip() == "1"
        elif key == "path" and enabled:
            value = value.strip()
            scenes.append(json.loads(value) if value.startswith('"') else value.strip("'"))
    return scenes
