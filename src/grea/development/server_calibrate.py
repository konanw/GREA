"""Compare how players really get on with how the game is meant to be: when they reach a step, and where they stop.

Reads what `<server> admin progress` prints. Bots on a test server or a simulation write the same format, so real and
simulated players go through the same calculation.
"""
import json
import os
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.progress import EXPORT_HEAD, EXPORT_LINE, PLAN_DOCUMENT, REPORT, REPORT_DOCUMENT
from grea.kernel.errors import fail
from grea.kernel.io import safe

NOTES = (
    "一段用时：一半的人在这么久以内走完这一段。还没走完的人按“至少已经用了这么久”算进去，不会因为只看走完的人而显得太快。",
    "停下：已经安静了超过 quietMinutes 的人。他们可能不玩了，也可能明天再来，隔几天用新的导出再看一次。",
    "服务端只在有东西变化时知道玩家在玩。长时间没有变化的玩法会少算时间，用 admin progress 的 --idle 调。",
)


def read_export(path):
    """(head, players) of an export. Whatever has more in it than numbers is refused, not ignored."""
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        fail("PROGRESS_EXPORT", str(path), str(error))
    rows, checks = [], (Draft202012Validator(EXPORT_HEAD), Draft202012Validator(EXPORT_LINE))
    for number, line in enumerate((line for line in lines if line.strip()), 1):
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        problem = next(checks[number > 1].iter_errors(row), None)
        if problem:  # the message of the validator would repeat the content
            fail("PROGRESS_EXPORT", f"{path}, line {number}", "Expected the output of `admin progress`: a head, then one player a line with numbers only. "
                 f"Wrong at {'.'.join(map(str, problem.path)) or 'the line itself'} ({problem.validator})")
        rows.append(row)
    if not rows or len(rows) - 1 != rows[0]["players"]:
        fail("PROGRESS_EXPORT", str(path), "The file is cut off: the number of players is not the one in its first line")
    for number, row in enumerate(rows[1:], 2):
        if [s["step"] for s in row["steps"]] != list(range(1, len(row["steps"]) + 1)):
            fail("PROGRESS_EXPORT", f"{path}, line {number}", "The steps of a player have to be 1, 2, 3 …")
    return rows[0], rows[1:]


def read_plan(path):
    try:
        plan = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        fail("PROGRESS_PLAN", str(path), str(error))
    problems = sorted(Draft202012Validator(PLAN_DOCUMENT).iter_errors(plan), key=lambda e: list(map(str, e.path)))
    if problems:
        fail("PROGRESS_PLAN", str(path), "; ".join(f"{'.'.join(map(str, e.path)) or '$'}: {e.message}" for e in problems[:8]))
    for before, after in zip(plan["steps"], plan["steps"][1:]):
        if after["step"] <= before["step"] or after["minutes"] <= before["minutes"]:
            fail("PROGRESS_PLAN", str(path), f"steps and minutes have to rise: {before['name']} → {after['name']}")
    return plan


def middle(times):
    """When half are through, from (minutes, passed) pairs; those who are not through count for as long as they were seen
    (Kaplan-Meier). Returns (minutes, None), or (None, at least this long) when that cannot be seen yet."""
    left, share = len(times), 1.0
    for at in sorted({t for t, _ in times}):
        here = [passed for t, passed in times if t == at]
        share *= 1 - sum(here) / left
        if share <= 0.5 + 1e-9:
            return round(at, 1), None
        left -= len(here)
    return None, round(max((t for t, _ in times), default=0), 1) if times else None


def pace(players, measure, start, end, quiet):
    """How players came from step `start` (0: the beginning) to step `end`."""
    stretch, total, count = [], [], {"passed": 0, "stopped": 0, "going": 0}
    for player in players:
        at = {0: 0.0, **{s["step"]: s[measure] for s in player["steps"]}}
        total.append((at.get(end, player[measure]), end in at))
        if start not in at:
            continue
        stretch.append((max(at.get(end, player[measure]) - at[start], 0.0), end in at))
        count["passed" if end in at else "stopped" if player["quiet"] >= quiet else "going"] += 1
    minutes, least = middle(stretch)
    return {"began": len(stretch), **count, "minutes": minutes, "atLeast": least, "total": middle(total)[0]}


def judge(real, simulated, target, limits):
    ratio, found = limits["ratio"], []

    def add(kind, message):
        found.append({"kind": kind, "message": message})

    sure = real["minutes"] if real["minutes"] is not None else real["atLeast"]
    about = f"{sure:g} 分钟" if real["minutes"] is not None else f"至少 {sure:g} 分钟"
    if sure >= target * ratio:
        add("slow", f"要 {about}，目标是 {target:g} 分钟，是目标的 {sure / target:.1f} 倍")
    elif real["minutes"] is not None and real["minutes"] * ratio <= target:
        add("fast", f"只要 {about}，目标是 {target:g} 分钟")
    share = real["stopped"] / real["began"]
    if share >= limits["stopShare"]:
        add("stops", f"{real['began']} 人走到这里，{real['stopped']} 人停下了（{share:.0%}）")
    if simulated and simulated["minutes"] is not None and simulated["began"] >= limits["minPlayers"]:
        low, high = sorted((max(sure, 0.05), max(simulated["minutes"], 0.05)))
        if high >= low * ratio and (real["minutes"] is not None or simulated["minutes"] < sure):
            add("simulation", f"真人要 {about}，模拟要 {simulated['minutes']:g} 分钟，模拟在这一段不像真人")
    return found


def calibrate(data, plan, out, simulated=None):
    plan, target = read_plan(plan), safe(out)
    if target.exists():
        raise ValueError(f"{target} already exists")
    head, players = read_export(data)
    other_head, others = read_export(simulated) if simulated else (None, [])
    if other_head and (other_head["step"], other_head["idleMinutes"]) != (head["step"], head["idleMinutes"]):
        fail("PROGRESS_EXPORT", str(simulated), "Both exports need the same --step and --idle")
    measure, limits, stretches, before = plan["measure"], plan["limits"], [], {"step": 0, "minutes": 0}
    for step in plan["steps"]:
        real = pace(players, measure, before["step"], step["step"], limits["quietMinutes"])
        fake = pace(others, measure, before["step"], step["step"], limits["quietMinutes"]) if other_head else None
        minutes, judged = round(step["minutes"] - before["minutes"], 1), real["began"] >= limits["minPlayers"]
        stretches.append({"step": step["step"], "name": step["name"], "target": {"minutes": minutes, "total": step["minutes"]}, "real": real, "simulated": fake,
                          "judged": judged, "findings": judge(real, fake, minutes, limits) if judged else []})
        before = step
    facts = lambda h: {key: h[key] for key in ("players", "skipped", "idleMinutes")}  # noqa: E731
    verdict = "findings" if any(s["findings"] for s in stretches) else "clear" if all(s["judged"] for s in stretches) else "incomplete"
    report = {"contract": REPORT, "verdict": verdict, "measure": measure, "limits": limits, "data": facts(head), "simulation": other_head and facts(other_head),
              "stretches": stretches, "notes": [*NOTES, *([f"有 {head['skipped']} 人没有算：流水里没有他们的开头。"] if head["skipped"] else [])]}
    Draft202012Validator(REPORT_DOCUMENT).validate(report)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".grea-calibrate-", dir=target.parent) as work:
        folder = Path(work) / "output"
        folder.mkdir()
        (folder / "calibration.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        (folder / "calibration.md").write_text(markdown(report), encoding="utf-8", newline="\n")
        os.replace(folder, target)
    status = {"findings": "failed", "clear": "ok", "incomplete": "not_run"}[verdict]
    return {**report, "status": status, "output": str(target), "report": str(target / "calibration.md")}


def markdown(report):
    def cell(value):
        return "—" if value is None else f"{value:g}"

    def need(real):
        return cell(real["minutes"]) if real["minutes"] is not None or real["atLeast"] is None else f"≥ {real['atLeast']:g}"

    title = {"findings": "有几段要看", "clear": "每一段都在范围内", "incomplete": "判断了的都在范围内，有几段人太少，没有判断"}[report["verdict"]]
    fake, limits = report["simulation"], report["limits"]
    lines = ["# 进度校准", "", f"**{title}。** 真人 {report['data']['players']} 人" + (f"，模拟 {fake['players']} 人" if fake else "，没有给模拟的数据") +
             f"。时间按{'玩的时间' if report['measure'] == 'played' else '日历时间'}算，单位是分钟。", ""]
    for stretch in report["stretches"]:
        lines += [f"- **{stretch['name']}**：{f['message']}" for f in stretch["findings"]]
    lines += ["", "## 每一段用多久", "", "| 走到 | 目标 | 真人 | 模拟 | 走到这一段的人 | 走完 | 停下 | 还在走 | 看什么 |", "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    words = {"slow": "太慢", "fast": "太快", "stops": "停下的人多", "simulation": "模拟不像"}
    for s in report["stretches"]:
        what = "、".join(words[f["kind"]] for f in s["findings"]) if s["judged"] else "人太少，没有判断"
        lines.append(f"| {s['name'].replace('|', '/')} | {cell(s['target']['minutes'])} | {need(s['real'])} | {need(s['simulated']) if s['simulated'] else '—'} | "
                     f"{s['real']['began']} | {s['real']['passed']} | {s['real']['stopped']} | {s['real']['going']} | {what} |")
    lines += ["", "## 从开始到这里一共多久", "", "| 走到 | 目标 | 真人 | 模拟 |", "| --- | --- | --- | --- |"]
    lines += [f"| {s['name'].replace('|', '/')} | {cell(s['target']['total'])} | {cell(s['real']['total'])} | {cell(s['simulated'] and s['simulated']['total'])} |" for s in report["stretches"]]
    lines += ["", "“—”是一半的人还没有走到，看不出来。", "", f"要看的界线由计划文件定：和目标差 {limits['ratio']:g} 倍以上，停下的人占 {limits['stopShare']:.0%} 以上，"
              f"安静 {limits['quietMinutes']:g} 分钟算停下，少于 {limits['minPlayers']} 人不判断。", ""]
    return "\n".join([*lines, *(f"- {note}" for note in report["notes"]), ""])
