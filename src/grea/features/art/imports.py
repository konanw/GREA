"""Import the accepted pictures into the user's project, and undo it."""

from pathlib import Path

from grea.kernel.errors import fail
from grea.kernel.io import load, read, write_json
from grea.kernel.unity_version import require_project

from . import confirm, replace
from .compare import read_check

CONTRACT = "grea-art-import/1"
TIMEOUT = 3600


def _root(value):
    root = Path(value).resolve()
    if not (root / "Assets").is_dir():
        fail("ART_PROJECT", root, "找不到工程。工程移动过时用 --project 指定。")
    require_project(root)
    return root


def _standing(check, confirmations, root):
    """The check with only the pictures whose confirmation covers exactly these files; the rest by reason."""
    left = {}
    for item in check["items"]:
        if item["verdict"] != "accepted":
            continue
        row = confirmations.get(item["id"])
        reason = ("notConfirmed" if row is None else "returned" if row["state"] != "confirmed" else "changed" if row["replacement"] != item["picked"]["sha256"] or not confirm.holds(row, root) else None)
        if reason:
            left.setdefault(reason, []).append(item["id"])
            item["verdict"] = "rejected"
    return left


def create(args, output, editor):
    check_path, check = read_check(args.check)
    root = _root(args.project or check["project"]["path"])
    if output.is_relative_to(root):
        fail("ART_OUTPUT", output, "输出目录要放在工程外面。")
    contract = replace.contract_of(args.contract)
    left = _standing(check, confirm.read(args.confirmed), root) if args.confirmed else {}
    if not any(item["verdict"] == "accepted" for item in check["items"]):
        fail("ART_NOTHING_CONFIRMED", args.confirmed or check_path, "没有可以导入的图片：" + ("；".join(f"{name} {len(ids)} 张" for name, ids in left.items()) or "检查没有通过的图片") + "。")
    bundles = replace.prepare(check, check_path.parent, root, contract, output)
    done, problem, states = replace.apply(root, editor, bundles, "apply", output, args.timeout or TIMEOUT)
    wrong = replace.holds(bundles, root, "replacement_sha256" if done else "source_sha256")
    items = [item["id"] for item in check["items"] if item["verdict"] == "accepted"]
    write_json(output / "import.json", dict(contract=CONTRACT, project=str(root), status="applied" if done and not wrong else "failed", confirmed=bool(args.confirmed),
                                            bundles=[path.relative_to(output).as_posix() for path in bundles], items=items, leftOut=left))
    if not done or wrong:
        fail("ART_IMPORT_FAILED", output / "editor.log", f"导入没有完成：{problem or '导入后的文件和预期不同'}" + (
            "。已换的图都已退回原样。" if not wrong else f"有 {len(wrong)} 张图没有退回，例如 {wrong[0]}，用 art rollback 处理。"), status="failed")
    return dict(status="ok", pictures=len(items), files=sum(states.values()), states=states, bundles=len(bundles), leftOut={name: len(ids) for name, ids in left.items()},
                confirmed=bool(args.confirmed), record=str(output / "import.json")), 0


def rollback(args, output, editor):
    folder = Path(args.imported).resolve()
    record = folder / "import.json"
    if not record.is_file():
        fail("ART_IMPORT", folder, "这不是 art import 的输出目录。")
    document = load(read(record))
    if document.get("contract") != CONTRACT:
        fail("ART_IMPORT", record, f"这不是 {CONTRACT} 文件。")
    root = _root(args.project or document["project"])
    bundles = [folder / name for name in document["bundles"]]
    for path in bundles:
        if not (path / "theme-plan.json").is_file() or path.parent != folder / "bundles":
            fail("ART_IMPORT", path, "导入时的增量包不完整，不能回退。")
    done, problem, states = replace.apply(root, editor, bundles, "rollback", output, args.timeout or TIMEOUT)
    wrong = replace.holds(bundles, root, "source_sha256")
    if not done or wrong:
        fail("ART_ROLLBACK_FAILED", output / "editor.log", f"回退没有完成：{problem or '文件和原来不同'}。还有 {len(wrong)} 张图不是原样" + (f"，例如 {wrong[0]}。" if wrong else "。"), status="failed")
    write_json(output / "rollback.json", dict(contract=CONTRACT, project=str(root), status="rolled_back", states=states, items=document["items"]))
    return dict(status="ok", files=sum(states.values()), states=states, record=str(output / "rollback.json")), 0
