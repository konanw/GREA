"""What an acceptance run says at its end: only what did not pass, for which commit and package, how busy the machine was,
and what changed since the tests ran last."""

import contextlib
from pathlib import Path

from grea.kernel.io import load, read

from .flow_runner import BASIS_TEXT, RECEIPT_BYTES, STATUS_TEXT, shell

LOOKED_BACK = 30  # earlier runs


# -- earlier runs ------------------------------------------------------------------------------------------------


def _json(path):
    with contextlib.suppress(OSError, ValueError):
        return load(read(path, max_bytes=RECEIPT_BYTES))


def earlier_runs(output, tree, flow):
    """Runs of the same working tree that lie next to this one, the newest first."""
    found = []
    for path in output.parent.glob("*/flow.json") if output.parent.is_dir() else ():
        document = _json(path) if path.parent != output else None
        if document and document.get("flow") == flow and document["request"].get("tree") == tree:
            found.append((document["createdUtc"], path.stat().st_mtime, str(path.parent)))
    return [folder for _, _, folder in sorted(found, reverse=True)[:LOOKED_BACK]]


def verdicts(folder):
    """{(step, test): passed, failed or busy} of a run. A step without single tests counts as one test without a name."""
    state = (_json(Path(folder) / "state.json") or {}).get("steps", {})
    found = {}
    for step, row in state.items():
        items = (_json(Path(folder) / row["directory"] / "items.json") if "directory" in row else None) or {}
        for kind in ("passed", "failed", "busy"):
            found.update({(step, test["id"]): kind for test in items.get(kind, ())})
        if "items" in row.get("outputs", {}) and not any(items.get(kind) for kind in ("passed", "failed", "busy", "notRun")):
            found[step, ""] = "passed" if row["status"] == "ok" else "failed"
    return found


def _about(folder):
    folder = Path(folder)
    facts = ((_json(folder / "report.json") or {}).get("product") or {}).get("facts") or {}
    return dict(run=str(folder), commit=facts.get("commit"), load=(facts.get("machine") or {}).get("load"))


def compare(now, folders, whole):
    """Every test against its latest earlier result. ``whole``: nothing was left out, so a missing test is worth a line."""
    seen_in = {folder: seen for folder in folders if (seen := verdicts(folder))}  # A run that was stopped at once says nothing.
    folders = list(seen_in)
    if not folders or not now:
        return None
    before, place, newest = {}, {}, seen_in[folders[0]]
    for index, seen in enumerate(seen_in.values()):
        for key, state in seen.items():
            if key not in before or before[key] == "busy" != state:  # What failed on a busy machine is no verdict.
                before[key], place[key] = state, index
    rows = dict(broken=[], still=[], fixed=[], added=[], gone=[])
    for key, state in sorted(now.items()):
        old = before.get(key)
        if state == "failed" and old in ("passed", "failed"):
            kind = "broken" if old == "passed" else "still"
        elif state == "passed" and old in ("failed", "busy"):
            kind = "fixed"
        elif old is None:
            kind = "added"
        else:
            continue
        rows[kind].append(dict(step=key[0], id=key[1], since=place.get(key)))
    steps = {step for step, _ in now}
    if whole:
        rows["gone"] = [dict(step=step, id=ident, since=0) for step, ident in sorted(newest.keys() - now.keys()) if ident and step in steps]
    used = sorted({row["since"] for name in ("broken", "still", "fixed", "gone") for row in rows[name]} | {0})
    names = {index: _about(folders[index]) for index in used}
    for name in rows:
        rows[name] = [dict(step=row["step"], id=row["id"], **({} if row["since"] is None else dict(run=names[row["since"]]["run"]))) for row in rows[name]]
    return dict(rows, runs=list(names.values()))


# -- words -------------------------------------------------------------------------------------------------------


AGAIN = {"passed": "重跑过了", "failed": "重跑还是没过", "notRun": "重跑没跑成", "busy": "重跑时机器还是忙", None: "还没有重跑"}


def named(row):
    return " / ".join(filter(None, (row["step"], row["id"]))) + (f"：{row['text']}" if row.get("text") else "")


def answer(result):
    """What a person reads first: only what did not pass, and for what it was."""
    facts = result["product"]["facts"]
    counts, compared = facts["counts"], facts["comparison"]
    head = "全部通过" if result["status"] == "ok" and result["product"]["complete"] else "没有全部通过" if facts["notPassed"] or counts["busy"] else "还没有跑完"
    busy = f"忙时没过 {counts['busy']}，" if counts["busy"] else ""
    lines = [f"{head}：没过 {counts['failed']}，{busy}没跑 {counts['notRun']}，过了 {counts['passed']}。"]
    if facts["commit"]:
        lines.append(f"提交 {facts['commit'][:10]} {facts['subject']}" + (f"；包 {facts['packageSha256'][:12]}" if facts["packageSha256"] else ""))
    marks = {}
    if compared:
        marks = {(row["step"], row["id"]): f"（新坏，{Path(row['run']).name} 里是过的）" for row in compared["broken"]}
        marks |= {(row["step"], row["id"]): "（上次也没过）" for row in compared["still"]}
        marks |= {(row["step"], row["id"]): "（以前没跑过）" for row in compared["added"]}
    for row in sorted(facts["notPassed"], key=lambda row: "新坏" not in marks.get((row["step"], row["id"]), "")):
        lines.append(f"- 没过 {' / '.join(filter(None, (row['step'], row['id'])))}{marks.get((row['step'], row['id']), '')}" + (f"：{row['text']}" if row["text"] else ""))
    lines += [f"- 忙时没过，{AGAIN[row['again']]} {named(row)}" for row in facts["busy"] if row["again"] != "failed"]
    lines += [f"- 没跑 {named(row)}" for row in facts["notRun"]]
    if facts["stepsNotRun"]:
        lines.append("- 没跑的步骤：" + "、".join(facts["stepsNotRun"]))
    if facts["outsideSelection"]:
        lines.append(f"- 清单里另有 {facts['outsideSelection']} 段没有选，这次没跑")
    if compared:
        lines += _changes(compared)
    return lines


def _changes(compared):
    fixed, gone = compared["fixed"], compared["gone"]
    lines = [f"和上次比：新坏 {len(compared['broken'])}，上次也没过 {len(compared['still'])}，修好 {len(fixed)}，第一次跑 {len(compared['added'])}。"]
    if fixed:
        lines.append("- 修好 " + "、".join(named(row) for row in fixed[:20]))
    if gone:
        lines.append(f"- 上一轮有、这次没有 {len(gone)} 条：" + "、".join(named(row) for row in gone[:20]))
    return lines


def _load(value):
    return f"平均 {value['mean']:g}，最高 {value['peak']:g}" if value else "没有记录"


def markdown(result):
    first, *rest = answer(result)
    lines = [f"# {first}", "", *rest, ""]
    if result["product"]["path"]:
        lines += [f"包：`{result['product']['path']}`", ""]
    if result["next"]:
        lines += ["继续：", "", "```sh", shell(result["next"]), "```", ""]
    facts = result["product"]["facts"]
    loads = facts["machine"]["steps"]
    lines += ["## 步骤", "", "| 步骤 | 结果 | 次数 | 用时（秒） | 机器负载 | 记录 |", "| --- | --- | --- | --- | --- | --- |"]
    for row in result["steps"]:
        outputs = row.get("outputs", {})
        place = outputs.get("summary") or outputs.get("markdown") or outputs.get("log") or outputs.get("report") or row.get("directory", "")
        lines.append(f"| {row['id']} | {STATUS_TEXT[row['status']]} | {row['attempts']} | {row.get('seconds', 0):.0f} | "
                     f"{_load(loads[row['id']]) if row['id'] in loads else ''} | {'`' + place + '`' if place else ''} |")
    lines += ["", *_machine(facts)]
    if facts["busy"]:
        lines += ["", "## 忙时没过", "", "机器太忙时没过的，不算通过，也不算真失败。以重跑的结果为准。", "",
                  "| 步骤 | 段 | 第一次 | 当时负载 | 第二次 | 两次的记录 |", "| --- | --- | --- | --- | --- | --- |"]
        lines += [f"| {row['step']} | {row['id'] or '整步'} | {row['text'].replace('|', chr(92) + '|')} | {_load(row['load'])} | {AGAIN[row['again']]} | "
                  + "、".join(f"`{place}`" for place in row["places"]) + " |" for row in facts["busy"]]
    failures = [(row["id"], item) for row in result["steps"] if row["status"] != "ok" for item in row.get("failures", [])[-1:]]
    for step, item in failures:
        lines += ["", f"## {step}", "", f"`{item['code']}` {item['message']}"]
        if words := [word for word in item.get("details") or () if isinstance(word, str)]:
            lines += ["", "```text", *words, "```"]
    if result["followUps"]:
        lines += ["", "## 要留意", "", *(f"- `{row['code']}` {row['message']}" for row in result["followUps"])]
    lines += ["", "## 这一轮的条件", "", *(f"- {row['name']}：`{row['value']}`（{BASIS_TEXT[row['basis']]}）" for row in result["inferred"]),
              "", "## 没有验证", "", *(f"- {item}" for item in result["notVerified"])]
    return "\n".join(lines).rstrip() + "\n"


def _machine(facts):
    machine, compared = facts["machine"], facts["comparison"]
    if machine["load"] is None:
        return ["这个系统读不到机器负载，没有记录，也没有按负载等待。"]
    lines = [f"机器负载是一分钟内排队的程序数，这台机器有 {machine['processors']} 个处理器。整轮{_load(machine['load'])}"
             + (f"；清单里定的上限是 {machine['limit']:g}。" if machine["limit"] else "；清单没有定上限，忙不忙没有判断。")]
    if compared:
        lines += [f"- 比较对象 `{Path(row['run']).name}`：提交 {(row['commit'] or '不明')[:10]}，负载{_load(row['load'])}" for row in compared["runs"]]
    return lines
