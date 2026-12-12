"""Render time-relative server profiles at the moment a case starts."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil


TOKEN = re.compile(r"\{\{now(?:([+-])(\d+))?(?:\|(epoch|secondOfDayUtc|weekdayUtc))?\}\}")


def _value(match, now):
    sign, amount, form = match.groups()
    moment = now + (int(amount) if sign == "+" else -int(amount)) if amount else now
    if form == "secondOfDayUtc":
        return moment % 86400
    if form == "weekdayUtc":
        # Sunday is 0, matching the common server-side weekday convention.
        return (datetime.fromtimestamp(moment, timezone.utc).weekday() + 1) % 7
    return moment


def _render(node, now):
    if isinstance(node, dict):
        return {key: _render(value, now) for key, value in node.items()}
    if isinstance(node, list):
        return [_render(value, now) for value in node]
    if isinstance(node, str):
        whole = TOKEN.fullmatch(node)
        if whole:
            return _value(whole, now)
        return TOKEN.sub(lambda match: str(_value(match, now)), node)
    return node


def render_profile(template, target, now):
    """Copy a profile directory, replacing {{now±N[|form]}} tokens in JSON files.

    A JSON string that is exactly one token becomes an integer; tokens inside longer
    strings become text. Other files are copied byte for byte.
    """
    template, target = Path(template), Path(target)
    if not template.is_dir():
        raise ValueError(f"Expected an existing profile template directory: {template}")
    now = int(now)
    target.mkdir(parents=True)
    for source in sorted(template.rglob("*")):
        destination = target / source.relative_to(template)
        if source.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.suffix == ".json":
            document = json.loads(source.read_text(encoding="utf-8"))
            destination.write_text(json.dumps(_render(document, now), ensure_ascii=False, indent=2) + "\n",
                                   encoding="utf-8", newline="\n")
        else:
            shutil.copy2(source, destination)
    return target
