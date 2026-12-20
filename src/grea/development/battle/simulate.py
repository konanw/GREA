"""Compile a project's battle code without Unity, run many battles or one record, and work out the difficulty curve."""

import json
import math
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.common import package_root
from grea.contracts.battle import RECORD_DOCUMENT, REPLAY, RESULT, RESULT_DOCUMENT, SPEC_DOCUMENT
from grea.host.roslyn import resolve_toolchain
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, new_output, read, safe, sha, write_json

HOST = Path(__file__).with_name("BattleHost.cs")
FRAMEWORK = "com.grea.framework"
CONTRACTS = ("Runtime/Foundation/Contracts", "Runtime/Game/Contracts")
ENGINE = re.compile(r"^\s*using\s+(?:static\s+)?(Unity(?:Engine|Editor)[\w.]*)\s*;", re.M)
BATTLES, MAX_SECONDS, JUMP, CHECKS = 200, 600, 20, 100
NOTES = ("胜率区间是 95% 置信区间。只有区间也不重叠时，才把相邻关卡的差别标为突变。",
         "各存档、各关卡的第 N 场使用同一个种子，便于比较。",
         "产出和消耗是每场的平均值，包含失败的场次。",
         "操作由游戏自己的自动操作给出，结果代表这种打法的水平，不代表真实玩家。")


def read_spec(project, spec):
    path = Path(spec)
    path = path if path.is_absolute() else Path(project) / path
    if not path.is_file():
        fail("BATTLE_SPEC", path, "找不到战斗模拟的说明文件。")
    document = load(read(path))
    if error := next(Draft202012Validator(SPEC_DOCUMENT).iter_errors(document), None):
        fail("BATTLE_SPEC", f"{path}#{'/'.join(map(str, error.absolute_path)) or '$'}", error.message[:500])
    return document


def inside(project, name, what):
    place = (project / name).resolve()
    if Path(name).is_absolute() or not place.is_relative_to(project) or not place.exists():
        fail("BATTLE_PATH", name, f"{what}写工程内已有的相对路径。")
    return place


def framework(project):
    """The engine-free contracts of the project's own framework package, or of the one GREA ships."""
    root = project / "Packages" / FRAMEWORK
    if not root.is_dir():
        root = package_root() / "tools/unity/framework/packages" / FRAMEWORK
    if not (root / CONTRACTS[1] / "Battle/BattleSession.cs").is_file():
        fail("BATTLE_FRAMEWORK", root, "工程里的 com.grea.framework 还没有战斗模拟，需要 0.20.0 或更新的版本。")
    return [path for part in CONTRACTS for path in sorted((root / part).rglob("*.cs"))]


def game_sources(project, names):
    files = []
    for name in names:
        place = inside(project, name, "sources ")
        files += sorted(path for path in place.rglob("*.cs")) if place.is_dir() else [place]
    files = list(dict.fromkeys(files))
    engine = [(path, found[1]) for path in files if (found := ENGINE.search(path.read_text(encoding="utf-8-sig")))]
    if engine:
        listed = "、".join(f"{path.relative_to(project).as_posix()}（{name}）" for path, name in engine[:8])
        fail("BATTLE_NEEDS_UNITY", engine[0][0], f"{len(engine)} 个战斗代码文件引用了 Unity，无法脱离画面运行：{listed}。请把战斗规则和画面分开，规则只用 Grea.Game.Battle 提供的输入。")
    if not files:
        fail("BATTLE_PATH", ", ".join(names), "sources 里没有 C# 文件。")
    return files


def compiler():
    tools = resolve_toolchain()
    root = Path(tools["sdkRoot"]).parents[1]
    version = lambda path: [int(part) for part in re.findall(r"\d+", path)]
    packs = sorted((root / "packs/Microsoft.NETCore.App.Ref").glob("8.*/ref/net8.0"), key=lambda path: version(path.parts[-3]))
    runtimes = sorted((root / "shared/Microsoft.NETCore.App").glob("8.*"), key=lambda path: version(path.name))
    if not packs or not runtimes:
        fail("BATTLE_DOTNET", root, "这套 .NET 8 SDK 缺少引用程序集或运行时，请重新安装完整的 SDK。")
    return tools, packs[-1], runtimes[-1].name


def compile_host(files, folder):
    tools, pack, runtime = compiler()
    assembly = folder / "BattleHost.dll"
    response = folder / "battle.rsp"
    response.write_text("\n".join(["-nologo", "-target:exe", "-optimize+", "-nowarn:1701,1702", f'-out:"{assembly}"', *(f'-r:"{path}"' for path in sorted(pack.glob("*.dll"))),
                                   *(f'"{path}"' for path in [*files, HOST])]), encoding="utf-8", newline="\n")
    done = subprocess.run([tools["dotnet"], tools["compiler"], f"@{response}"], stdin=subprocess.DEVNULL, capture_output=True, timeout=300, cwd=folder)
    text = (done.stdout + done.stderr).decode("utf-8", "replace")
    if done.returncode:
        errors = [line.strip() for line in text.splitlines() if ": error " in line]
        fail("BATTLE_COMPILE", files[0], f"战斗代码编译失败，{len(errors)} 个错误，第一个：{(errors or [text[-600:]])[0][:800]}")
    assembly.with_suffix(".runtimeconfig.json").write_text(json.dumps(dict(runtimeOptions=dict(
        tfm="net8.0", framework=dict(name="Microsoft.NETCore.App", version=runtime), configProperties={"System.Globalization.Invariant": True}))), encoding="utf-8", newline="\n")
    return tools["dotnet"], assembly


def run_host(project, spec, job, timeout, progress):
    """(what the host found, SHA-256 of the battle code)."""
    sources = game_sources(project, spec["sources"])
    config = {name: str(inside(project, path, "config ")) for name, path in spec["config"].items()}
    code = sha(encoded({path.relative_to(project).as_posix(): sha(path.read_bytes()) for path in sources}))
    with tempfile.TemporaryDirectory(prefix="grea-battle-") as name:
        folder = Path(name).resolve()
        progress("编译战斗代码")
        dotnet, assembly = compile_host([*framework(project), *sources], folder)
        # Not write_json: it sorts names, and the account states keep the order of the spec.
        (folder / "job.json").write_text(json.dumps(dict(job, game=spec["game"], config=config), ensure_ascii=False), encoding="utf-8", newline="\n")
        environment = {key: value for key, value in os.environ.items() if not key.startswith(("DOTNET_", "COMPlus_"))}
        with (folder / "host.log").open("wb") as errors:  # Closed before it is read and the folder goes: Windows insists.
            process = subprocess.Popen([dotnet, str(assembly), str(folder / "job.json"), str(folder / "result.json")], cwd=folder, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=errors, env=dict(environment, DOTNET_ROLL_FORWARD="Major"))
            try:
                code_number = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                fail("BATTLE_TIME_LIMIT", spec["game"], f"超过 {timeout} 秒没有跑完，已停止。减少场次，或用 --timeout 加长。", status="failed")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        log = (folder / "host.log").read_text(encoding="utf-8", errors="replace")
        if code_number:
            lines = [line.strip() for line in log.splitlines() if line.strip() and not line.startswith("PROGRESS")]
            first = (lines or [f"退出码 {code_number}"])[-1]
            kind, _, text = first.partition(" ")
            if kind == "ENTRY":
                fail("BATTLE_GAME", spec["game"], text[:800])
            if kind == "START":
                fail("BATTLE_CANNOT_START", spec["game"], f"战斗无法开始（存档状态 / 关卡）：{text[:800].rstrip(".")}。请核对说明文件里的存档、关卡和配置。")
            fail("BATTLE_FAILED", spec["game"], f"战斗程序出错：{first[:800]}")
        return load(read(folder / "result.json", max_bytes=1 << 30), max_nodes=200_000_000), code


def chosen_levels(spec, wanted):
    levels = spec["levels"]
    if isinstance(levels, dict):
        if levels["last"] < levels["first"]:
            fail("BATTLE_SPEC", "levels", "levels 的 last 小于 first。")
        levels = [str(number) for number in range(levels["first"], levels["last"] + 1)]
    if not wanted:
        return levels
    picked = []
    for item in wanted:
        first, dash, last = item.partition("..")
        ends = (first, last) if dash else (item, item)
        if any(end not in levels for end in ends) or levels.index(ends[1]) < levels.index(ends[0]):
            fail("BATTLE_LEVEL", item, f"没有这个关卡或范围。说明文件里是 {levels[0]} 到 {levels[-1]}，共 {len(levels)} 关。范围写作 3..8。")
        picked += levels[levels.index(ends[0]):levels.index(ends[1]) + 1]
    return [level for level in levels if level in picked]


def chosen_profiles(spec, wanted):
    if missing := [name for name in wanted if name not in spec["profiles"]]:
        fail("BATTLE_PROFILE", missing[0], "说明文件里没有这个存档状态，可选：" + "、".join(spec["profiles"]))
    return {name: value for name, value in spec["profiles"].items() if not wanted or name in wanted}


def wilson(wins, battles, z=1.959964):
    """95% confidence interval of a rate; unlike the plain formula it stays sensible near 0% and 100%."""
    rate, square = wins / battles, z * z
    middle, scale = rate + square / (2 * battles), 1 + square / battles
    reach = z * math.sqrt(rate * (1 - rate) / battles + square / (4 * battles * battles))
    return [round(max(0.0, (middle - reach) / scale), 4), round(min(1.0, (middle + reach) / scale), 4)]


def summary(row, per_second):
    ticks, battles = row["ticks"], row["battles"]
    at = lambda share: round(ticks[min(battles - 1, int(share * battles))] / per_second, 2)
    mean = lambda sums: {name: round(value / battles, 4) for name, value in sums.items()}
    return dict({key: row[key] for key in ("profile", "level", "battles", "wins", "losses", "timeouts", "errors", "errorTexts", "seeds", "record")},
                winRate=round(row["wins"] / battles, 4), winRateRange=wilson(row["wins"], battles),
                seconds=dict(mean=round(sum(ticks) / battles / per_second, 2), p10=at(0.1), median=at(0.5), p90=at(0.9)),
                gains=mean(row["gains"]), costs=mean(row["costs"]), facts=mean(row["facts"]))


def find_jumps(cells, points):
    """Neighbouring levels whose win rates differ by more than the limit and by more than chance."""

    def change(before, after):
        if abs(after["winRate"] - before["winRate"]) * 100 < points:
            return None
        low, high = sorted((before, after), key=lambda cell: cell["winRate"])
        return None if low["winRateRange"][1] >= high["winRateRange"][0] else "harder" if after is low else "easier"

    jumps = []
    for name in dict.fromkeys(cell["profile"] for cell in cells):
        row = [cell for cell in cells if cell["profile"] == name]
        steps, index = [change(*pair) for pair in zip(row, row[1:])], 0
        while index < len(steps):
            kind, following = steps[index], steps[index + 1] if index + 1 < len(steps) else None
            alone = kind and following and kind != following
            if kind:
                part = row[index:index + (3 if alone else 2)]
                jumps.append(dict(profile=name, kind=dict(harder="spike", easier="dip")[kind] if alone else kind, before=part[0]["level"], level=part[1]["level"],
                                  after=part[2]["level"] if alone else None, winRates=[cell["winRate"] for cell in part]))
            index += 2 if alone else 1
    return jumps


def simulate(project, spec, output, *, profiles=(), levels=(), battles=None, seed=1, jobs=None, timeout=3600, progress=lambda text: None):
    project = safe(project)
    document = read_spec(project, spec)
    accounts, stages = chosen_profiles(document, profiles), chosen_levels(document, levels)
    battles = battles or document.get("battles", BATTLES)
    output = new_output(output)
    records = output / "records"
    records.mkdir()
    job = dict(profiles=accounts, levels=stages, battles=battles, seed=seed, jobs=jobs or os.cpu_count() or 1, checks=CHECKS,
               maxSeconds=document.get("maxSeconds", MAX_SECONDS), records=str(records))
    progress(f"{len(accounts)} 个存档状态 × {len(stages)} 关 × {battles} 场")
    found, code = run_host(project, document, job, timeout, progress)
    cells = [summary(row, found["ticksPerSecond"]) for row in found["cells"]]
    points = document.get("jumpPoints", JUMP)
    result = dict(contract=RESULT, verdict="unstable" if found["unstableCount"] else "errors" if any(cell["errors"] for cell in cells) else "ok",
                  createdUtc=datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), game=found["game"], config=found["config"], codeSha256=code,
                  seed=seed, battlesPerCell=battles, maxSeconds=job["maxSeconds"], jumpPoints=points,
                  reproducible=dict(repeated=found["checks"], different=found["unstableCount"], examples=found["unstable"]),
                  cells=cells, jumps=find_jumps(cells, points), notes=list(NOTES))
    Draft202012Validator(RESULT_DOCUMENT).validate(result)
    write_json(output / "simulation.json", result)
    from .page import write

    write(result, output / "index.html")
    if not any(records.iterdir()):
        records.rmdir()
    return dict(result, report=str(output / "index.html"), result=str(output / "simulation.json"))


def replay(project, spec, record, *, out=None, timeout=600, progress=lambda text: None):
    """Run one recorded battle again with the project's present code and configuration."""
    project, path = safe(project), Path(record).absolute()
    document = read_spec(project, spec)
    if not path.is_file():
        fail("BATTLE_RECORD", path, "找不到这条战斗记录。")
    recorded = load(read(path, max_bytes=256 * 1024**2))
    if error := next(Draft202012Validator(RECORD_DOCUMENT).iter_errors(recorded), None):
        fail("BATTLE_RECORD", path, error.message[:500])
    found, _ = run_host(project, document, dict(record=str(path)), timeout, progress)
    now, saved = found["now"], None
    if out:
        saved = Path(out).absolute()
        if saved.exists():
            fail("OUTPUT_EXISTS", saved, "这个文件已经存在，不会覆盖。")
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps(now, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    return dict(contract=REPLAY, same=found["same"], configChanged=found["configChanged"], level=recorded["level"], seed=recorded["seed"],
                recorded=dict(outcome=recorded["outcome"], ticks=recorded["ticks"], error=recorded.get("error")),
                now=dict(outcome=now["outcome"], ticks=now["ticks"], error=now.get("error")), seconds=round(now["ticks"] / recorded["ticksPerSecond"], 2),
                difference=None if found["same"] else dict(what=found["difference"], tick=found["tick"], second=round(found["tick"] / recorded["ticksPerSecond"], 2),
                                                           expected=found["expected"], actual=found["actual"]),
                **({"record": str(saved)} if saved else {}))
