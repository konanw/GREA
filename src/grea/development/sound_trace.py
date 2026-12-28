"""What a recording of the game says about its sounds: how often each one starts, how many overlap, how long a row gets.

It reads the folder that GREA_AUDIO_TRACE writes: ``clips.jsonl`` with one line per start and ``mix.wav`` with what the
listener heard. A project with a log of its own can write the same lines; only ``event``, ``t`` and ``clip`` are needed.
The trace names the clip of an AudioSource. Sounds started with PlayOneShot have none there, so they are missing."""
from collections import defaultdict
import json
from pathlib import Path
import re
import unicodedata

from grea.kernel.errors import fail

from .sound_measure import FULL, Unreadable, sixteen, decibels, flat_tops, wav_header

MINUTE = 60
SHORTEST = 10   # seconds; a shorter recording says nothing about a minute
PLACES = 5      # moments named for one finding


def plain(name):
    """One spelling for a name: file systems and engines store accents differently."""
    return unicodedata.normalize("NFC", name)


def folders(path):
    """The runs below a trace folder, in order. Each Player process writes its own run-N."""
    path = Path(path).resolve()
    if path.is_file():
        return [path.parent] if path.name == "clips.jsonl" else fail("SOUND_TRACE", str(path), "Expected clips.jsonl or the folder that holds it")
    if (path / "clips.jsonl").is_file():
        return [path]
    found = [one.parent for one in path.glob("*/clips.jsonl")]
    if not found:
        fail("SOUND_TRACE", str(path), "No clips.jsonl here. Run the test Player with GREA_AUDIO_TRACE=<this folder>")
    return sorted(found, key=lambda one: [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", one.name)])


def _number(value, instead):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else instead


def _lines(path):
    """(starts, first and last second, second in which the mix begins, lines that cannot be read)."""
    starts, times, begins, broken = [], [], None, 0
    with path.open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                at = row["t"]
                if _number(at, None) is None or (row.get("event") == "play" and not isinstance(row["clip"], str)):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                broken += 1  # a Player that was stopped leaves half a line
                continue
            times.append(at)
            if row.get("event") == "listener" and begins is None:
                begins = at
            if row.get("event") == "play":
                speed = abs(_number(row.get("pitch"), 1)) or 1
                starts.append(dict(at=at, clip=plain(row["clip"]), seconds=max(0, _number(row.get("length"), 0)) / speed, loop=row.get("loop") is True,
                                   volume=_number(row.get("volume"), None)))
    starts.sort(key=lambda row: row["at"])
    return starts, (min(times), max(times)) if times else None, begins, broken


def _mix(path):
    """Length, peak and cut-off places of the recorded sound, read a second at a time because it can last an hour."""
    with path.open("rb") as stream:
        kind, channels, rate, bits, size = wav_header(stream)
        frame, left, peak, places, second = channels * bits // 8, size, 0, [], 0
        while left > 0 and (data := stream.read(min(left, rate * frame))):
            left -= len(data)
            values = sixteen(data[:len(data) // frame * frame], kind, bits)
            if not values:
                break
            peak = max(peak, max(values), -min(values))
            cut = sorted(place for index in range(channels) for place in flat_tops(values[index::channels]))
            places += [second + place / rate for place in cut]
            second += len(values) / channels / rate
    return dict(seconds=round(second, 2), peak=round(decibels(peak / FULL), 1), flatTops=len(places), at=[round(place, 2) for place in _apart(places)])


def _apart(times, gap=1.0):
    """The first few moments that are more than ``gap`` seconds apart; what follows closely is the same event to a listener."""
    found = []
    for time in times:
        if not found or time - found[-1] > gap:
            found.append(time)
    return found[:PLACES]


def busiest(times, begin, end):
    """(starts per minute, second in which that minute begins). A recording shorter than a minute is scaled up, a very short one is not judged."""
    if end - begin < SHORTEST:
        return None, begin
    if end - begin < MINUTE:
        return round(len(times) * MINUTE / (end - begin), 1), begin
    best, first, start = 0, 0, begin
    for last, time in enumerate(times):
        while time - times[first] >= MINUTE:
            first += 1
        if last - first + 1 > best:
            best, start = last - first + 1, times[first]
    return best, start


def longest_row(times, gap):
    """(starts, first second, last second) of the longest row in which each start follows within ``gap`` seconds."""
    best, first = (0, 0, 0), 0
    for index, time in enumerate(times):
        if index and time - times[index - 1] > gap:
            first = index
        best = max(best, (index - first + 1, times[first], time), key=lambda row: row[0])
    return best


def most_at_once(starts):
    """(sounds, second) at which most of the given starts are heard together."""
    changes = sorted((moment, change) for row in starts if row["seconds"] for moment, change in ((row["at"], 1), (row["at"] + row["seconds"], -1)))
    count, best = 0, (0, 0)
    for moment, change in changes:  # at one moment the end of a sound comes before the start of the next
        count += change
        if count > best[0]:
            best = count, moment
    return best


def read(folder):
    """One run: its seconds, every clip with its starts, and the recorded sound."""
    starts, times, begins, broken = _lines(folder / "clips.jsonl")
    run = dict(name=folder.name, folder=str(folder), starts=starts, brokenLines=broken, mix=None)
    mix = folder / "mix.wav"
    if mix.is_file():
        try:
            run["mix"] = dict(_mix(mix), file=str(mix))
        except Unreadable as error:
            run["mixProblem"] = f"mix.wav was not finished; the Player has to quit by itself ({error})"
    run["begin"], run["end"] = times or (0, 0)
    run["mixBegins"] = run["begin"] if begins is None else begins
    if run["mix"]:
        run["end"] = max(run["end"], run["mixBegins"] + run["mix"]["seconds"])
    return run


def count(run, row_gap):
    """Per clip of a run: starts, busiest minute, longest row and most of it at once."""
    clips = defaultdict(list)
    for row in run["starts"]:
        clips[row["clip"]].append(row)
    found = {}
    for name, rows in clips.items():
        times = [row["at"] for row in rows]
        minute, since = busiest(times, run["begin"], run["end"])
        amount, first, last = longest_row(times, row_gap)
        same, moment = most_at_once([row for row in rows if not row["loop"]])
        found[name] = dict(run=run["name"], starts=len(rows), perMinute=minute, scaled=run["end"] - run["begin"] < MINUTE, busiestFrom=round(since, 2), row=amount, rowFrom=round(first, 2), rowTo=round(last, 2),
                           same=same, sameAt=round(moment, 2), loop=any(row["loop"] for row in rows),
                           volume=max((row["volume"] for row in rows if row["volume"] is not None), default=None))
    return found
