"""The findings of a sound check as one local page with a player next to each sound, because only listening decides."""
import html
from pathlib import Path

TITLES = {
    "unreadable": "打不开", "empty": "没有声音", "ring": "像铃声", "sharp": "太尖", "too-often": "响得太勤", "in-a-row": "连着响", "same-together": "同一个声音叠着响",
    "together": "同时响的太多", "clipped": "爆音", "too-loud": "太响", "too-quiet": "太轻", "uneven": "和同组差太多", "starts-with-step": "开头有咔嗒声",
    "ends-with-step": "结尾有咔嗒声", "loop-step": "循环的接缝有咔嗒声", "too-long": "太长"}
MISSING = {
    "files": "没有给声音文件，只数了录音里的次数", "recording": "没有给录音，不知道每个声音多久响一次", "banks": "声音库要先导出成声音文件",
    "played-without-file": "录音里放过，但给的文件里没有同名的", "run": "记录里没有一个声音的名字；用 PlayOneShot 放的声音记不下来", "per-minute": "录音不到 10 秒，不算每分钟几次",
    "mix": "mix.wav 没有写完，Player 要自己退出才写得完", "no-mix": "没有 mix.wav，不知道混音有没有爆音"}
LEAD = 2   # seconds of the recording played before the moment a finding names
STYLE = """
body{margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1d2330;background:#f5f7fa}
main{max-width:1080px;margin:0 auto;padding:20px}h1{font-size:22px;margin:0 0 6px}h2{font-size:18px;margin:26px 0 8px}.muted{color:#5b6475}
section{background:#fff;border:1px solid #dde2ea;border-radius:6px;padding:10px 14px;margin:0 0 10px}h3{font-size:15px;margin:0;overflow-wrap:anywhere}
p{margin:2px 0}ul{margin:4px 0;padding-left:20px}audio{height:32px;vertical-align:middle;margin:4px 8px 4px 0}
table{border-collapse:collapse;background:#fff}td,th{border-bottom:1px solid #dde2ea;padding:4px 10px;text-align:right}td:first-child,th:first-child{text-align:left;overflow-wrap:anywhere}
"""


def _seconds(value):
    return f"{int(value // 60)} 分 {value % 60:.0f} 秒" if value >= 60 else f"{value:.1f} 秒"


def explain(row, begin=0):
    """One finding in a sentence. ``begin`` is the second in which the recorded sound begins, so that moments fit its player."""
    at = _seconds(max(0, row["at"] - begin)) if "at" in row else ""
    rule, limit = row["rule"], row.get("limit")
    if rule == "unreadable":
        return row["problem"]
    if rule == "empty":
        return f"游戏放了 {row['starts']} 个声音，录下来是静音" if "starts" in row else "文件是空的，或者整条都是静音"
    if rule == "ring":
        joint = "两样都超过" if limit["both"] else "常响的声音，超过一样就算"
        return (f"{row['hertz']} 赫兹上下有一个音很突出：比旁边高 {row['spike']:g} 分贝（线是 {limit['spike']:g}），和自己隔一个周期的相似程度 {row['pitch']:g}"
                f"（线是 {limit['pitch']:g}）；{joint}")
    if rule == "sharp":
        return f"3000 赫兹以上占 {row['high']:.0%}（常响的声音，线是 {limit:.0%}）"
    if rule == "too-often":
        return f"一分钟响 {row['perMinute']:g} 次（线是 {limit:g}），从第 {at}开始数"
    if rule == "in-a-row":
        return f"从第 {at}起连着响 {row['row']} 次，前后共 {row['until'] - row['at']:.1f} 秒（线是 {limit['count']} 次，每次隔 {limit['gap']:g} 秒以内）"
    if rule == "same-together":
        return f"第 {at}同时响着 {row['count']} 个（线是 {limit}）"
    if rule == "together":
        return f"第 {at}同时响着 {row['count']} 个声音（线是 {limit}）：{'、'.join(row['sounds'][:12])}"
    if rule == "clipped":
        return f"有 {row['places']} 处被削平（线是 {limit}）" + (f"，第一处在第 {at}" if at else "")
    if rule in ("too-loud", "too-quiet"):
        return f"最响的 0.2 秒是 {row['loudness']:g} 分贝（线是 {limit:g}）"
    if rule == "uneven":
        gap = row["loudness"] - row["middle"]
        return f"{row['loudness']:g} 分贝，比同组的中间值{'响' if gap > 0 else '轻'} {abs(gap):.0f} 分贝（线是 {limit:g}）"
    if rule == "too-long":
        return f"长 {row['seconds']:g} 秒（线是 {limit:g}）；是音乐的话，在规则里分到一个 loop 的组"
    where = {"starts-with-step": "第一下就跳到", "ends-with-step": "收尾时还有", "loop-step": "头尾接起来差"}[rule]
    return f"{where}满幅的 {row['share']:.0%}（线是 {limit:.0%}）"


def _player(file, moment=None):
    source = Path(file).as_uri() + (f"#t={max(0, moment - LEAD):.1f}" if moment is not None else "")
    return f'<audio controls preload=none src="{html.escape(source)}"></audio>'


def _card(name, rows, report, files):
    runs = {run["name"]: run for run in report["runs"]}
    heard, e = report["clips"].get(name), html.escape
    body = [f"<section><h3>{e(name)}</h3>"]
    found = files.get(name, [])
    body += [f"<p class=muted>{e(row['path'])}{_player(row['file'])}</p>" for row in found if "problem" not in row]
    if heard:
        often = ("录音太短，算不出每分钟几次" if heard["perMinute"] is None
                 else f"合每分钟 {heard['perMinute']:g} 次（录音不到一分钟，折算的）" if heard["scaled"] else f"最忙的一分钟 {heard['perMinute']:g} 次")
        body.append(f"<p class=muted>录音 {e(heard['run'])} 里响了 {heard['starts']} 次，{often}</p>")
    body.append("<ul>")
    for row in rows:
        run = runs.get(row.get("run"))
        line = f"<b>{TITLES[row['rule']]}</b>：{e(explain(row, run['mixBegins'] if run else 0))}"
        if len(found) > 1 and "path" in row:
            line += f"（{e(row['path'])}）"
        if "reason" in row:
            line += f"<br><span class=muted>已接受：{e(row['reason'])}</span>"
        if run and run["mix"] and "at" in row:
            line += "<br>录音里的这一段" + _player(run["mix"]["file"], row["at"] - run["mixBegins"])
        body.append(f"<li>{line}</li>")
    return "".join(body) + "</ul></section>"


def _cards(title, rows, report, files):
    if not rows:
        return []
    names = {}
    for row in rows:
        names.setdefault(row.get("sound") or row["run"], []).append(row)
    return [f"<h2>{title}（{len(names)}）</h2>", *(_card(name, each, report, files) for name, each in names.items())]


def _missing(row):
    if row["what"] == "lines":
        said = f"clips.jsonl 有 {row['count']} 行读不出来"
    else:
        said = MISSING[row["what"]]
    return html.escape((f"{row['run']}：" if "run" in row else "") + said + ("：" + "、".join(row["sounds"]) if "sounds" in row else ""))


def _table(report):
    rows = ["<details><summary>全部声音的读数</summary><table><tr><th>声音<th>秒<th>响度<th>突出（分贝）<th>相似<th>赫兹<th>3000 赫兹以上<th>每分钟"]
    for row in sorted((row for row in report["files"] if "loudness" in row), key=lambda row: row["path"]):
        heard = row["played"] and row["played"]["perMinute"]
        rows.append(f"<tr><td>{html.escape(row['path'])}<td>{row['seconds']:g}<td>{row['loudness']:g}<td>{row['spike']:g}<td>{row['pitch']:g}<td>{row['hertz']}"
                    f"<td>{row['high']:.0%}<td>{'' if heard is None else format(heard, 'g')}")
    return "\n".join(rows) + "</table></details>"


def write(report, path):
    files = {}
    for row in report["files"]:
        files.setdefault(row["sound"], []).append(row)
    first, later = ([row for row in report["findings"] if row["often"] == often] for often in (True, False))
    body = [f"<!doctype html><html lang=zh-CN><meta charset=utf-8><title>声音体检</title><style>{STYLE}</style><main><h1>声音体检</h1>",
            "<p>下面是机器按数字挑出来、要人听的。数字能说一个声音像不像铃声、多响、一分钟几次，说不了好不好听。没挑出来的也不等于好听。</p>",
            f"<p class=muted>查了 {len(report['files'])} 个文件、{len(report['runs'])} 段录音。"
            + ("用的是自带的线，只是例子，请按自己的游戏改。" if report["rules"]["source"] is None else f"规则：{html.escape(report['rules']['source'])}") + "</p>"]
    body += _cards("先听：常响的，或录音里挑出来的", first, report, files)
    body += _cards("再听：不常响，或者不知道多久响一次的", later, report, files)
    if not report["findings"]:
        body.append("<h2>没有挑出要听的</h2>")
    if report["notChecked"]:
        body.append("<h2>没有查到的</h2><ul>" + "".join(f"<li>{_missing(row)}</li>" for row in report["notChecked"]) + "</ul>")
    body += _cards("已经听过、决定保留的", report["accepted"], report, files)
    if report["acceptedWithoutUse"]:
        body.append("<h2>规则里用不上的“已接受”</h2><ul>" + "".join(f"<li>{html.escape('、'.join(row['match']))}：{html.escape(row['reason'])}</li>" for row in report["acceptedWithoutUse"]) + "</ul>")
    path.write_text("\n".join([*body, _table(report), "</main></html>"]) + "\n", encoding="utf-8", newline="\n")
