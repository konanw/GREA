"""Put checked pictures into a project and take them out again.

The pictures go through ``ui theme-assets``: bundles that hold the old and the new file, applied by the Editor, which
compares GUIDs, sprite settings and hashes first and leaves ``.meta`` files alone. This module writes the mapping from
the check, splits it into bundles of the size the tool accepts, and runs one Editor for all of them.
"""

import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image

from grea.common import package_root
from grea.contracts.change import validate as validate_contract
from grea.kernel.errors import fail
from grea.kernel.io import load, read, sha, write_json
from grea.kernel.unity_version import require_project

from . import sprites

ROWS, PIXELS, BYTES = 256, 60_000_000, 120 * 1024**2  # just below the limits of theme-assets
HERE = Path(__file__).with_name("targets")
FOLDER = "Assets/GreaArt"


def contract_of(path):
    """The change contract a person wrote for this product; theme-assets and the Editor check it again."""
    path = Path(path)
    if not path.is_file():
        fail("ART_CONTRACT", path, "找不到变更合同。")
    document = load(read(path))
    return validate_contract(document)


def rows_of(check, folder, root):
    """(one mapping row per project file of the accepted pictures, number of files that already hold the new picture).
    Refuses files that changed in any other way since the check."""
    rows, changed, done = [], [], 0
    for item in check["items"]:
        if item["verdict"] != "accepted":
            continue
        new = folder / item["picked"]["path"]
        if not new.is_file() or sha(new.read_bytes()) != item["picked"]["sha256"]:
            fail("ART_CHECK_CHANGED", item["picked"]["path"], "检查通过的图片后来被改过。重新运行 art check。")
        for file in item["files"]:
            target, meta = root / file["path"], root / (file["path"] + ".meta")
            now = sha(target.read_bytes()) if target.is_file() and meta.is_file() else None
            if now == item["picked"]["sha256"]:
                done += 1
                continue
            if now != file["sha256"]:
                changed.append(file["path"])
                continue
            with Image.open(target) as image:
                width, height, alpha = image.width, image.height, image.convert("RGBA").getchannel("A").getextrema()[0] < 255
            rows.append(dict(usage="ui_sprite", alpha_required=alpha, asset=file["path"], replacement=Path(item["picked"]["path"]).name, source_sha256=file["sha256"],
                             replacement_sha256=item["picked"]["sha256"], meta_sha256=sha(meta.read_bytes()), guid=file["guid"],
                             sprite=sprites.contract(meta.read_text(encoding="utf-8", errors="replace"), width, height),
                             _pixels=2 * width * height, _bytes=target.stat().st_size + new.stat().st_size + meta.stat().st_size))
    if changed:
        fail("ART_PROJECT_CHANGED", changed[0], f"工程里有 {len(changed)} 张图在检查之后变了。重新运行 art check。")
    return rows, done


def split(rows):
    """Rows in groups that one bundle can hold."""
    groups, pixels, size = [[]], 0, 0
    for row in rows:
        if groups[-1] and (len(groups[-1]) >= ROWS or pixels + row["_pixels"] > PIXELS or size + row["_bytes"] > BYTES):
            groups.append([])
            pixels = size = 0
        groups[-1].append({name: value for name, value in row.items() if not name.startswith("_")})
        pixels, size = pixels + row["_pixels"], size + row["_bytes"]
    return groups


def prepare(check, folder, root, contract, output):
    """Write maps/ and bundles/ below ``output``; returns the bundle folders."""
    from jsonschema.exceptions import ValidationError

    from grea.common import GreaError
    from grea.features.ui.theme_assets import create

    rows, done = rows_of(check, folder, root)
    if not rows:
        fail("ART_ALREADY_IN_PLACE" if done else "ART_NOTHING_ACCEPTED", folder, "这些图片已经在工程里了。" if done else "没有可以导入的图片。")
    (output / "maps").mkdir()
    (output / "bundles").mkdir()
    bundles = []
    for number, group in enumerate(split(rows), 1):
        mapping, bundle = output / "maps" / f"{number:03d}.json", output / "bundles" / f"{number:03d}"
        write_json(mapping, dict(schema_version=1, change_contract=contract, assets=group))
        try:
            create(root, folder / "accepted", mapping, bundle)
        except (GreaError, ValueError, ValidationError) as error:
            fail("ART_MAPPING", mapping, f"theme-assets 拒绝了这份映射：{getattr(error, 'message', None) or error}")
        bundles.append(bundle)
    return bundles


def companions(root, *names):
    """Copy the Editor scripts into the project; returns the folder to remove afterwards."""
    folder = root / FOLDER
    if folder.exists() or folder.with_name(folder.name + ".meta").exists():
        fail("ART_FOLDER_EXISTS", folder, "工程里已有 Assets/GreaArt。可能是上次中断留下的，确认后删除它和它的 .meta 再重试。")
    (folder / "Editor").mkdir(parents=True)
    # Its own namespace: a project may already hold the script for use by hand.
    apply = (package_root() / "tools/unity/audit/ThemeAssetApply.cs").read_text(encoding="utf-8").replace("namespace Grea.Tools", "namespace GreaArtTools", 1)
    (folder / "Editor/ThemeAssetApply.cs").write_text(apply, encoding="utf-8", newline="\n")
    for name in names:
        shutil.copyfile(HERE / name, folder / "Editor" / name)
    return folder


def remove(folder):
    shutil.rmtree(folder, ignore_errors=True)
    folder.with_name(folder.name + ".meta").unlink(missing_ok=True)


def run_editor(project, editor, method, log, timeout, **arguments):
    """Run one Editor method in batch mode; returns (exit code or None after a timeout, the cause its log proves)."""
    from grea.features.workflow.editors import log_failure

    require_project(project)
    if (project / "Temp/UnityLockfile").exists():
        fail("ART_PROJECT_OPEN", project, "这个工程正在 Unity 里打开，先关掉它。确认没有打开时，删除工程的 Temp/UnityLockfile 再重试。")
    command = [editor, "-batchmode", "-projectPath", str(project), "-executeMethod", method, "-logFile", str(log)]
    for name, value in arguments.items():
        command += ["-" + name, str(value)]
    try:
        code = subprocess.run(command, capture_output=True, text=True, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        code = None
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    if code == 0:
        return 0, None
    reason = log_failure(text)
    line = next((line for line in text.splitlines() if line.startswith("GREA_ART_FAILED")), None)
    return code, reason["message"] if reason else line or (f"Unity 在 {timeout} 秒内没有结束。" if code is None else f"Unity 退出码 {code}。")


def receipts(folder):
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.json"))]


def apply(root, editor, bundles, action, output, timeout):
    """Run the bundles in the user's project; returns (done, problem, files per state)."""
    (output / "receipts").mkdir()
    job = output / "job.json"
    write_json(job, dict(action=action, bundles=[str(path) for path in bundles], reports=str(output / "receipts")))
    folder = companions(root, "GreaArtBatch.cs")
    try:
        code, problem = run_editor(root, editor, "GreaArtTools.GreaArtBatch.Run", output / "editor.log", timeout, greaArtJob=job)
    finally:
        remove(folder)
    states = {}
    for receipt in receipts(output / "receipts"):
        for row in receipt["outcomes"] if receipt["action"] == action else ():
            states[row["state"]] = states.get(row["state"], 0) + 1
    return code == 0, problem, states


def holds(bundles, root, key):
    """Files of the bundles whose content in the project is not the one named by ``key``."""
    wrong = []
    for bundle in bundles:
        for row in json.loads((bundle / "theme-plan.json").read_text(encoding="utf-8"))["bundle"]:
            target = root / row["asset"]
            if not target.is_file() or sha(target.read_bytes()) != row[key]:
                wrong.append(row["asset"])
    return wrong
