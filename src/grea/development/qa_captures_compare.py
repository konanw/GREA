"""Pair the pictures of two suite runs and rank them by how much changed.

Functional assertions do not see a lost effect, a stretched icon or a covered window. Comparing the same step of the
same case before and after a change puts those first in a short list for a person to look at. Animated windows differ in
every run, so a difference is a reason to look, never a verdict."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import html
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from grea.contracts.qa_progression import RESULT_CONTRACT
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, write_json
from .qa_captures import collect

CONTRACT = "grea-qa-captures-compare/1"
SAMPLE = (188, 334)  # small enough to hide antialiasing and text subpixels
PIXEL = 24  # grey-level difference that counts as changed


def _pictures(path):
    path = Path(path).resolve()
    path = path / "results.json" if path.is_dir() else path
    document = load(read(path, 256 * 1024 * 1024))
    if not isinstance(document, dict) or document.get("contract") != RESULT_CONTRACT:
        fail("QA_CAPTURES_INPUT", str(path), "Expected progression suite results")
    found = defaultdict(list)
    for row in collect(document["cases"], path.parent):
        # An inserted capture step shifts step numbers, so the window takes part in the key as well.
        found[row["case"], row["phase"], row["window"]].append(row)
    return path, found


def _pair(before, after):
    """Pair pictures of one window in one scene by step, then in order."""
    steps = {row["step"]: row for row in before}
    left = [row for row in before if row["step"] not in {r["step"] for r in after}]
    for row in after:
        yield (steps.get(row["step"]) or (left.pop(0) if left else None)), row


def measure(old, new):
    """(share of changed pixels, mean grey difference, sizes differ)."""
    with Image.open(old) as a, Image.open(new) as b:
        sizes = a.size != b.size
        sample = SAMPLE if a.height >= a.width else SAMPLE[::-1]
        difference = ImageChops.difference(a.convert("RGB").resize(sample), b.convert("RGB").resize(sample)).convert("L")
    histogram = difference.histogram()
    return round(sum(histogram[PIXEL:]) / sum(histogram), 4), round(ImageStat.Stat(difference).mean[0], 2), sizes


def _page(rows, folder, total):
    style = ("body{font:14px sans-serif;margin:20px;background:#f4f4f4}.g{display:grid;gap:16px;"
             "grid-template-columns:repeat(auto-fill,minmax(420px,1fr))}figure{margin:0;background:#fff;padding:8px}"
             ".p{display:flex;gap:4px}img{width:50%}figcaption{font-size:12px;word-break:break-all}")
    body = [f"<!doctype html><meta charset=utf-8><title>Captures</title><style>{style}</style>",
            f"<h1>{len(rows)} of {total} pairs, old left, new right, most changed first</h1><div class=g>"]
    for row in rows:
        body.append(f'<figure><div class=p><img loading=lazy src="{row["images"][0]}"><img loading=lazy src="{row["images"][1]}"></div>'
                    f'<figcaption><b>{row["changed"]:.1%}</b> {html.escape(row["label"] or row["window"])}<br>'
                    f'{html.escape(row["window"])} · {html.escape(row["case"])}</figcaption></figure>')
    (folder / "index.html").write_text("\n".join(body) + "</div>\n", encoding="utf-8", newline="\n")


def compare(old, new, output, *, per_window=2, limit=200, minimum=0.0):
    old_path, before = _pictures(old)
    new_path, after = _pictures(new)
    pairs, unpaired = [], []
    for key, rows in after.items():
        for one, two in _pair(before.get(key, []), rows):
            if one is None:
                unpaired.append({name: two[name] for name in ("window", "case", "phase", "step")})
            else:
                pairs.append(dict({name: two[name] for name in ("window", "case", "phase", "step", "label")},
                                  old=one["file"], new=two["file"]))
    out = new_output(output, [old_path, new_path])

    def work(row):
        changed, mean, sizes = measure(row["old"], row["new"])
        return dict(row, changed=changed, mean=mean, sizeChanged=sizes)
    with ThreadPoolExecutor(8) as pool:
        pairs = sorted(pool.map(work, pairs), key=lambda row: (-row["changed"], -row["mean"], row["case"], str(row["step"])))
    seen, shown = defaultdict(int), []
    for row in pairs:  # the same window in many cases would push every other window off the list
        if row["changed"] >= minimum and seen[row["window"]] < per_window and len(shown) < limit:
            seen[row["window"]] += 1
            shown.append(row)
    (out / "images").mkdir()

    def save(item):
        number, row = item
        names = [f"images/{number:04d}-{side}.jpg" for side in ("old", "new")]
        for name, source in zip(names, (row["old"], row["new"])):
            with Image.open(source) as image:
                image.convert("RGB").save(out / name, quality=86)
        row["images"] = names
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(save, enumerate(shown, 1)))
    _page(shown, out, len(pairs))
    missing = sorted({key[2] for key in before} - {key[2] for key in after})
    counts = dict(pairs=len(pairs), shown=len(shown), unpaired=len(unpaired), windows=len({row["window"] for row in pairs}),
                  over20percent=sum(row["changed"] > .2 for row in pairs), over5percent=sum(row["changed"] > .05 for row in pairs))
    write_json(out / "captures-compare.json", dict(contract=CONTRACT, old=str(old_path), new=str(new_path), counts=counts,
                                                   pairs=pairs, unpaired=unpaired, windowsOnlyInOld=missing, visual="not_judged"))
    # Two runs without a common picture say nothing about the windows.
    return dict(status="ok" if pairs else "not_checked", report=str(out / "captures-compare.json"), page=str(out / "index.html"), counts=counts,
                top=[{name: row[name] for name in ("window", "case", "changed")} for row in shown[:10]], visual="not_judged")
