"""Start a suite case at a chosen time by shifting the server's clock.

A shift is one offset from the wall clock. The main scene, its cold restart and every case that continues its save use
the same offset, so time keeps running forward against the saved data. The server confirms the shift in its ready line.
"""

from datetime import datetime, timedelta, timezone
import re

from grea.contracts.qa_progression import WEEKDAYS

# A ready line may round; a real mismatch is hours or an unshifted clock.
TOLERANCE_SECONDS = 1.0


def _zone(text):
    sign = -1 if text.startswith("-") else 1
    hours, minutes = (int(part) for part in re.split(":", text[1:]))
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def shift(spec, inherited, now, *, continues):
    """Offset in seconds for a case starting at ``now`` whose save already runs ``inherited`` seconds off."""
    if spec is None:
        return inherited
    if "offsetSeconds" in spec:
        offset = inherited + spec["offsetSeconds"]
    elif "at" in spec:
        moment = datetime.fromisoformat(spec["at"])
        if moment.tzinfo is None:
            raise ValueError("clock.at needs a UTC offset, for example 2026-12-15T10:00:00+08:00")
        offset = moment.timestamp() - now
    else:
        zone = _zone(spec.get("utcOffset", "+00:00"))
        base = datetime.fromtimestamp(now + inherited, zone)
        parts = [int(part) for part in spec["timeOfDay"].split(":")]
        target = base.replace(hour=parts[0], minute=parts[1], second=parts[2] if len(parts) > 2 else 0, microsecond=0)
        # Always the next such time (on one of the weekdays, if given): a save never sees the clock move back.
        days = spec.get("weekdays", WEEKDAYS)
        while target < base or WEEKDAYS[target.weekday()] not in days:
            target += timedelta(days=1)
        offset = target.timestamp() - now
    if continues and offset < inherited - TOLERANCE_SECONDS:
        raise ValueError("The case clock would run backwards against the save it continues")
    return offset


def environment_value(offset):
    return f"offset:{offset:.3f}s"


def started(offset, now):
    return datetime.fromtimestamp(now + offset, timezone.utc).isoformat(timespec="seconds")


def confirmed(payload, offset):
    """Whether the server's ready line says it runs on the requested shift."""
    applied = payload.get("clockOffsetSeconds", 0) if isinstance(payload, dict) else 0
    return type(applied) in (int, float) and abs(applied - offset) <= TOLERANCE_SECONDS
