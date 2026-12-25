"""Made-up sounds, computed here: a thump that is fine, and one sound for every fault. No recording and no asset of any game."""
import cmath
import json
import math
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import unicodedata
import wave

import pytest

from grea.contracts.sound_check import CONTRACT
from grea.development import sound_check, sound_measure
from grea.development.sound_check import check
from grea.kernel.errors import DevelopmentError

ROOT = Path(__file__).resolve().parents[2]
RATE = 22050
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")


# ---------- sounds ----------

def wav(path, values, rate=RATE, channels=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(struct.pack(f"<{len(values)}h", *(max(-32768, min(32767, round(value * 32767))) for value in values)))
    return path


def shaped(values, peak=.4):
    """Faded in and out, at a given peak."""
    edge, top = RATE // 200, max(map(abs, values))
    return [value * peak / top * min(1, index / edge, (len(values) - 1 - index) / edge) for index, value in enumerate(values)]


def thump(seed=1, seconds=.16, low=190, high=600, peak=.4):
    """A dull blow: a band of noise that dies away. It has no pitch, however often it is heard."""
    source, wide, narrow, found = random.Random(seed), 1 - math.exp(-2 * math.pi * high / RATE), 1 - math.exp(-2 * math.pi * low / RATE), []
    a = b = c = d = 0
    for index in range(int(seconds * RATE)):
        a += wide * (source.gauss(0, 1) - a)
        b += wide * (a - b)
        c += narrow * (b - c)
        d += narrow * (c - d)
        found.append((b - d) * math.exp(-index / RATE / seconds * 4))
    return shaped(found, peak)


def drum(peak=.4):
    """A deep drum: one pitch that falls from 160 to 50 hertz. It is a tone, but nobody calls it a bell."""
    phase, found = 0, []
    for index in range(int(.3 * RATE)):
        phase += 2 * math.pi * (50 + 110 * math.exp(-index / RATE / .04)) / RATE
        found.append(math.sin(phase) * math.exp(-index / RATE / .08))
    return shaped(found, peak)


def bell(seconds=.3, partials=((900, 1), (2480, .4)), peak=.4):
    return shaped([sum(share * math.sin(2 * math.pi * hertz * index / RATE) for hertz, share in partials) * math.exp(-index / RATE / seconds * 4)
                   for index in range(int(seconds * RATE))], peak)


def hum(seed=1):
    """A thump with a weak pitch in it: fine once, tiring when it is heard all the time."""
    noise, tone = thump(seed, .2, 500, 1600), bell(.2, ((980, 1),))
    return shaped([a + .33 * b for a, b in zip(noise, tone)])


def good(folder):
    for seed in range(3):
        wav(folder / f"闷响 {seed}.wav", thump(seed))
    wav(folder / "deep/鼓.wav", drum())
    wav(folder / "deep/drum-full.wav", drum(1.0))
    return folder


# ---------- recordings ----------

def play(at, clip, **more):
    return dict(dict(event="play", t=at, clip=clip, length=.2, loop=False, volume=1, pitch=1, group="", object="Fx"), **more)


def recording(folder, plays, seconds=60, mix=None):
    """The folder a test Player writes with GREA_AUDIO_TRACE."""
    folder.mkdir(parents=True)
    rows = [dict(event="start", t=.5, sampleRate=RATE, speakerMode="Mono"), dict(event="listener", t=1.0, object="Camera"), *plays, dict(event="frame", t=.5 + seconds, file="x.jpg")]
    (folder / "clips.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    if mix is not None:
        wav(folder / "mix.wav", mix)
    return folder


def rules(path, **more):
    path.write_text(json.dumps(dict(contract=CONTRACT, **more), ensure_ascii=False), encoding="utf-8")
    return path


def report(result):
    return json.loads(Path(result["report"]).read_text(encoding="utf-8"))


def named(result):
    return {(row["rule"], row.get("sound") or row["run"]) for row in report(result)["findings"]}


# ---------- files ----------

def test_good_sounds_are_not_reported(tmp_path):
    result = check([good(tmp_path / "声音 目录")], None, tmp_path / "out")
    assert result["status"] == "ok" and result["findings"] == {} and result["files"] == 5
    assert result["notChecked"] == [dict(what="recording", reason="no recording was given; how often a sound is heard is unknown")]
    assert result["listening"] == "not_judged"


def silence():
    return [0.0] * RATE


FAULTS = {
    "ring": bell(),
    "too-loud": [math.copysign(.7, math.sin(2 * math.pi * 1000 * index / RATE)) * min(1, index / 100, (RATE // 2 - index) / 100) for index in range(RATE // 2)],
    "too-quiet": thump(peak=.004),
    "clipped": [max(-1, min(1, value * 5)) for value in thump(peak=1)],
    "starts-with-step": thump()[600:],
    "ends-with-step": [math.sin(2 * math.pi * 150 * index / RATE) * .4 * min(1, index / 100) for index in range(int(150.25 * RATE / 150))],
    "empty": silence(),
    "too-long": [*thump(), *silence() * 6, *thump()],
}


@pytest.mark.parametrize("fault", FAULTS)
def test_every_fault_is_named_and_nothing_else(tmp_path, fault):
    wav(good(tmp_path / "in") / "坏的.wav", FAULTS[fault])
    limits = dict(ring=None) if fault in ("too-loud", "ends-with-step") else {}  # those two samples are pure tones
    result = check([tmp_path / "in"], None, tmp_path / "out", rules(tmp_path / "rules.json", limits=limits))
    found = {row for row in named(result) if row[0] != "uneven"}
    assert result["status"] == "partial" and found == {(fault, "坏的")}


@pytest.mark.parametrize("partials", [((900, 1),), ((620, 1), (1240, .6), (1500, .5), (1860, .4), (2600, .3)), ((700, 1), (2800, .3)), ((1050, 1), (1570, 1)), ((2200, 1), (4310, .7))],
                         ids=["tone", "bell", "marimba", "chime", "glass"])
def test_all_kinds_of_ringing_are_found(tmp_path, partials):
    wav(tmp_path / "in/x.wav", bell(.35, partials))
    assert named(check([tmp_path / "in"], None, tmp_path / "out")) == {("ring", "x")}


@pytest.mark.parametrize("seed", range(12))
def test_thumps_never_ring_even_by_the_strict_limits(tmp_path, seed):
    values = thump(seed, .1 + .02 * seed, 150 + 30 * seed, 500 + 60 * seed)
    found = sound_measure.tone([round(value * 32767) for value in values], RATE)
    assert found["spike"] <= 10 and found["pitch"] <= .4, found


def test_a_sound_unlike_its_group_is_reported(tmp_path):
    wav(good(tmp_path / "in") / "leise.wav", thump(9, peak=.02))
    result = check([tmp_path / "in"], None, tmp_path / "out", rules(tmp_path / "r.json", limits=dict(quietest=None)))
    assert named(result) == {("uneven", "leise")}


def test_files_that_hold_no_sound(tmp_path, monkeypatch):
    monkeypatch.setattr(sound_check.shutil, "which", lambda name: None)
    folder = good(tmp_path / "in")
    (folder / "null.wav").write_bytes(b"")
    (folder / "text.wav").write_text("no sound", encoding="utf-8")
    (folder / "bank.bnk").write_bytes(b"BKHD")
    result = check([folder], None, tmp_path / "out")
    assert named(result) == {("empty", "null"), ("unreadable", "text")}
    assert [row for row in result["notChecked"] if row["what"] == "banks"][0]["sounds"] == ["bank.bnk"]


def test_without_ffmpeg_other_formats_are_named_and_not_passed(tmp_path, monkeypatch):
    from grea.common import GreaError

    def missing(name):
        raise GreaError("PROVIDER_UNAVAILABLE", name)
    monkeypatch.setattr(sound_check, "executable_or_install", missing)
    (tmp_path / "in").mkdir()
    (tmp_path / "in/a.ogg").write_bytes(b"OggS")
    result = check([tmp_path / "in"], None, tmp_path / "out")
    assert result["status"] == "not_checked" and report(result)["findings"][0]["problem"] == "ffmpeg is needed to read it"


@needs_ffmpeg
def test_compressed_files_give_the_same_answer(tmp_path):
    source = wav(tmp_path / "a.wav", bell(.5))
    (tmp_path / "in").mkdir()
    for name in ("铃 1.mp3", "b.flac"):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(source), str(tmp_path / "in" / name)], check=True)
    assert named(check([tmp_path / "in"], None, tmp_path / "out")) == {("ring", "铃 1"), ("ring", "b")}


def test_every_kind_of_wav_is_read_alike(tmp_path):
    values = [round(value * 32767) for value in thump()]

    def file(name, kind, bits, data, extensible=False):
        size = bits // 8 * 1
        shape = struct.pack("<HHIIHH", 0xFFFE if extensible else kind, 1, RATE, RATE * size, size, bits)
        shape += struct.pack("<HHIH14s", 22, bits, 4, kind, b"\0" * 14) if extensible else b""
        body = b"WAVE" + b"LIST" + struct.pack("<I", 3) + b"abc\0" + b"fmt " + struct.pack("<I", len(shape)) + shape + b"data" + struct.pack("<I", len(data)) + data
        (tmp_path / name).write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
        return sound_measure.decode(tmp_path / name, None)
    plain = struct.pack(f"<{len(values)}h", *values)
    wide = b"".join(struct.pack("<i", value << 8)[:3] for value in values)
    results = [file("16.wav", 1, 16, plain), file("ex.wav", 1, 16, plain, True), file("24.wav", 1, 24, wide), file("32.wav", 1, 32, struct.pack(f"<{len(values)}i", *(v << 16 for v in values))),
               file("float.wav", 3, 32, struct.pack(f"<{len(values)}f", *(value / 32767 for value in values))), file("8.wav", 1, 8, bytes((value >> 8) + 128 for value in values))]
    for rate, channels, seconds in results:
        assert rate == RATE and seconds == pytest.approx(len(values) / RATE) and max(abs(a - b) for a, b in zip(channels[0], values)) <= 256
    assert all(list(channels[0]) == values for _, channels, _ in results[:5])


@pytest.mark.parametrize("values", [[.5], [.3] * 5000, [0, .3] * 3], ids=["one sample", "constant", "a few samples"])
def test_the_smallest_files_do_not_ring(tmp_path, values):
    row = sound_measure.measure(wav(tmp_path / "x.wav", values), None)
    assert row["spike"] < 10 or row["pitch"] < .4
    assert row["seconds"] == round(len(values) / RATE, 3)


def test_sides_that_cancel_each_other_are_still_heard(tmp_path):
    wav(tmp_path / "in/wide.wav", [side for value in bell() for side in (value, -value)], channels=2)
    assert named(check([tmp_path / "in"], None, tmp_path / "out")) == {("ring", "wide")}


def test_the_transform_is_the_one_of_the_textbook():
    source = random.Random(3)
    values = [source.gauss(0, 1) for _ in range(64)]
    direct = [abs(sum(value * cmath.exp(-2j * math.pi * step * index / 64) for index, value in enumerate(values))) ** 2 for step in range(33)]
    assert sound_measure._power(values, 64) == pytest.approx(direct)


def test_many_files_are_measured_in_processes_with_the_same_result(tmp_path):
    for index in range(sound_check.FEW + 2):
        wav(tmp_path / f"in/{index:02}.wav", bell() if index == 5 else thump(index))
    first = report(check([tmp_path / "in"], None, tmp_path / "out"))
    inline = [sound_measure.measure(Path(row["file"]), None) for row in first["files"]]
    assert [{key: row[key] for key in more} for row, more in zip(first["files"], inline)] == inline
    assert [row["sound"] for row in first["findings"]] == ["05"]


# ---------- recordings ----------

def test_a_sound_heard_all_the_time_is_held_to_stricter_limits_and_comes_first(tmp_path):
    folder = good(tmp_path / "in")
    wav(folder / "hum.wav", hum())
    wav(folder / "bell.wav", bell())
    assert named(check([folder], None, tmp_path / "files-only")) == {("ring", "bell")}
    seldom = recording(tmp_path / "seldom", [play(5 + 20 * index, "hum") for index in range(3)])
    assert named(check([folder], seldom, tmp_path / "out-seldom")) == {("ring", "bell")}
    always = recording(tmp_path / "always", [play(5 + 2 * index, "hum") for index in range(25)] + [play(9, "bell")])
    result = check([folder], always, tmp_path / "out-always")
    assert [(row["rule"], row["sound"], row["often"]) for row in report(result)["findings"]] == [("ring", "hum", True), ("ring", "bell", False)]


def test_a_dull_blow_may_be_heard_often_without_being_called_a_bell(tmp_path):
    folder = good(tmp_path / "in")
    trace = recording(tmp_path / "trace", [play(1 + 2.2 * index, name) for index in range(26) for name in ("闷响 1", "鼓")])
    assert check([folder], trace, tmp_path / "out")["findings"] == {}


def test_a_shrill_sound_is_reported_only_when_it_is_heard_often(tmp_path):
    source = random.Random(1)
    noise = [source.gauss(0, 1) for _ in range(RATE // 5)]
    wav(good(tmp_path / "in") / "hiss.wav", shaped([b - a for a, b in zip(noise, noise[1:])]))
    assert check([tmp_path / "in"], None, tmp_path / "files")["findings"] == {}
    trace = recording(tmp_path / "trace", [play(1 + 3 * index, "hiss") for index in range(19)])
    assert named(check([tmp_path / "in"], trace, tmp_path / "out")) == {("sharp", "hiss")}


def test_a_row_is_named_with_its_moment(tmp_path):
    plays = [play(20 + .8 * index, "叮") for index in range(9)] + [play(40 + 3 * index, "step") for index in range(6)]
    result = check([], recording(tmp_path / "trace", plays, mix=thump()), tmp_path / "out")
    assert named(result) == {("in-a-row", "叮")}
    row = report(result)["findings"][0]
    assert (row["row"], row["at"], row["until"]) == (9, 20, 26.4)
    page = Path(result["page"]).read_text(encoding="utf-8")
    assert "从第 19.0 秒起连着响 9 次" in page and "mix.wav#t=17.0" in page  # the recorded sound begins one second later than the clock


def test_the_busiest_minute_counts_and_not_the_average(tmp_path):
    plays = [play(200 + 1.5 * index, "tick") for index in range(38)]
    result = check([], recording(tmp_path / "trace", plays, seconds=600), tmp_path / "out")
    row = report(result)["findings"][0]
    assert (row["rule"], row["perMinute"], row["at"]) == ("too-often", 38, 200)


def test_a_short_recording_is_scaled_and_a_very_short_one_is_not_judged(tmp_path):
    half = check([], recording(tmp_path / "half", [play(1 + 1.4 * index, "tick") for index in range(20)], seconds=30), tmp_path / "out-half")
    heard = report(half)["clips"]["tick"]
    assert (heard["perMinute"], heard["scaled"], heard["starts"]) == (40, True, 20) and "折算" in Path(half["page"]).read_text(encoding="utf-8")
    brief = check([], recording(tmp_path / "brief", [play(1 + 1.4 * index, "tick") for index in range(4)], seconds=6), tmp_path / "out-brief")
    assert brief["findings"] == {} and brief["status"] == "partial" and "per-minute" in {row["what"] for row in brief["notChecked"]}


def test_sounds_at_the_same_time(tmp_path):
    many = [play(10 + .01 * index, f"s{index}", length=1) for index in range(8)] + [play(5, "music", length=60, loop=True)]
    same = [play(30 + .1 * index, "coin", length=.5) for index in range(3)]
    following = [play(40 + .5 * index, "end to end", length=.5) for index in range(4)]
    result = check([], recording(tmp_path / "trace", many + same + following), tmp_path / "out")
    assert named(result) == {("together", "trace"), ("same-together", "coin")}
    row = next(row for row in report(result)["findings"] if row["rule"] == "together")
    assert row["count"] == 8 and "music" not in row["sounds"]


def test_every_run_of_a_trace_is_read(tmp_path):
    for number in (1, 2, 10):
        recording(tmp_path / f"trace/run-{number}", [play(1 + index, "tick") for index in range(number * 4)])
    data = report(check([], tmp_path / "trace", tmp_path / "out"))
    assert [run["name"] for run in data["runs"]] == ["run-1", "run-2", "run-10"] and data["clips"]["tick"]["run"] == "run-10"


def test_a_trace_without_names_is_not_a_pass(tmp_path):
    result = check([], recording(tmp_path / "trace", []), tmp_path / "out")
    assert result["status"] == "not_checked" and any("PlayOneShot" in row["reason"] for row in result["notChecked"])


def test_what_a_recording_leaves_open_is_listed(tmp_path):
    trace = recording(tmp_path / "trace", [play(5, "unknown")])
    (trace / "mix.wav").write_bytes(b"\0" * 44)  # what a stopped Player leaves
    with (trace / "clips.jsonl").open("a", encoding="utf-8") as stream:
        stream.write('{"event":"play","t":59.1,"cl')
    result = check([good(tmp_path / "in")], trace, tmp_path / "out")
    assert result["status"] == "partial" and result["findings"] == {}
    own_log = check([tmp_path / "in"], recording(tmp_path / "own", [play(5, "鼓")]), tmp_path / "out-own")  # a project's own log has no mix
    assert own_log["status"] == "ok" and [row["what"] for row in own_log["notChecked"]] == ["no-mix"]
    page = Path(result["page"]).read_text(encoding="utf-8")
    assert "没有同名的：unknown" in page and "有 1 行读不出来" in page and "没有写完" in page
    assert {row["what"]: row.get("sounds") for row in result["notChecked"]} == {"played-without-file": ["unknown"], "mix": None, "lines": None}


def test_the_recorded_sound_itself(tmp_path):
    loud = recording(tmp_path / "loud", [play(5, "a")], mix=[*silence() * 3, *(max(-1, min(1, value * 5)) for value in thump(peak=1))])
    row = report(check([], loud, tmp_path / "out"))["findings"][0]
    assert row["rule"] == "clipped" and 4 <= row["at"] < 4.2
    mute = recording(tmp_path / "mute", [play(5, "a")], mix=silence())
    assert named(check([], mute, tmp_path / "out-mute")) == {("empty", "mute")}


def test_the_trace_component_writes_the_fields_that_are_read():
    source = (ROOT / "src/grea/development/targets/GreaDevelopmentAudioTrace.cs").read_text(encoding="utf-8")
    for field in ("event", "t", "clip", "length", "loop", "volume", "pitch"):
        assert f'\\"{field}\\":' in source
    assert '\\"event\\":\\"play\\"' in source and '\\"event\\":\\"listener\\"' in source and '"mix.wav"' in source


# ---------- rules ----------

def test_groups_have_limits_of_their_own(tmp_path):
    folder = tmp_path / "in"
    wav(folder / "音乐/主城.wav", [*bell(.5), *silence() * 6, *bell(.5)])
    wav(folder / "voice/hello.wav", bell())
    wav(folder / "loop/ok.wav", [math.sin(2 * math.pi * 110 * index / RATE + 1) * .3 for index in range(RATE)])
    wav(folder / "loop/bad.wav", [math.sin(2 * math.pi * 110.5 * index / RATE + 1) * .3 for index in range(RATE)])
    groups = [dict(name="music", match=["音乐/*", "loop/*"], loop=True), dict(name="voice", match=["voice/*"], limits=dict(ring=None))]
    assert named(check([folder], None, tmp_path / "out", rules(tmp_path / "r.json", groups=groups))) == {("loop-step", "bad")}


def test_accepted_sounds_stay_out_and_old_entries_are_shown(tmp_path):
    folder = good(tmp_path / "in")
    wav(folder / "coin.wav", bell())
    entries = [dict(match=["coin*"], rules=["ring"], reason="金币就要清脆"), dict(match=["gone.wav"], reason="old")]
    result = check([folder], None, tmp_path / "out", rules(tmp_path / "r.json", accepted=entries))
    assert (result["status"], result["accepted"], result["acceptedWithoutUse"]) == ("ok", 1, 1)
    page = Path(result["page"]).read_text(encoding="utf-8")
    assert "金币就要清脆" in page and "gone.wav" in page
    wav(folder / "coin.wav", [0.0] * 100)  # accepted as a bell, not as a silent file
    assert named(check([folder], None, tmp_path / "again", tmp_path / "r.json")) == {("empty", "coin")}


@pytest.mark.parametrize("more", [dict(limits=dict(ring=dict(spikes=3))), dict(recording=dict(row=dict(count=1))), dict(accepted=[dict(match=["a"])]), dict(accepted=[dict(match=["a"], rules=["noise"], reason="x")])])
def test_wrong_rules_are_refused(tmp_path, more):
    with pytest.raises(DevelopmentError) as error:
        check([good(tmp_path / "in")], None, tmp_path / "out", rules(tmp_path / "r.json", **more))
    assert error.value.code == "SOUND_RULES" and not (tmp_path / "out").exists()


def test_half_a_limit_keeps_the_other_half(tmp_path):
    found = sound_check.read_rules(rules(tmp_path / "r.json", limits=dict(ring=dict(spike=20)), recording=dict(often=dict(high=.9)),
                                         groups=[dict(name="a", match=["*"], limits=dict(ring=dict(pitch=.8)))]))
    assert found["limits"]["ring"] == dict(spike=20, pitch=.5, lowest=300) and found["groups"][0]["limits"]["ring"] == dict(spike=20, pitch=.8, lowest=300)
    assert found["recording"]["often"] == dict(perMinute=10, spike=10, pitch=.4, high=.9)


def test_names_with_accents_meet_their_file(tmp_path):
    wav(tmp_path / "in" / (unicodedata.normalize("NFD", "Glöckchen é") + ".wav"), hum())
    trace = recording(tmp_path / "trace", [play(1 + 2 * index, unicodedata.normalize("NFC", "Glöckchen é")) for index in range(28)])
    assert named(check([tmp_path / "in"], trace, tmp_path / "out")) == {("ring", "Glöckchen é")}


def test_the_page_is_safe_and_plays_the_original(tmp_path):
    wav(tmp_path / "声音 目录/a&b #1.wav", bell())
    page = Path(check([tmp_path / "声音 目录"], None, tmp_path / "out")["page"]).read_text(encoding="utf-8")
    assert "<h1>声音体检</h1>" in page and "a&amp;b #1.wav" in page and "%231.wav" in page and "像铃声" in page


def test_wrong_input_is_refused(tmp_path):
    for sounds, trace in (([], None), ([tmp_path / "missing"], None), ([], tmp_path)):
        with pytest.raises(DevelopmentError):
            check(sounds, trace, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_the_command(tmp_path):
    folder = good(tmp_path / "声音 目录")

    def run(name, *more):
        done = subprocess.run([sys.executable, "-m", "grea.cli", "qa", "sound-check", "--sounds", str(folder), "--output", str(tmp_path / name), *more], capture_output=True, text=True, encoding="utf-8")
        return done.returncode, json.loads(done.stdout)
    code, answer = run("one")
    assert code == 0 and answer["result"]["data"]["files"] == 5, answer
    wav(folder / "叮.wav", bell())
    code, answer = run("two", "--trace", str(recording(tmp_path / "trace", [play(1 + index, "叮") for index in range(40)])))
    assert code == 1 and [row["rule"] for row in answer["result"]["data"]["first"]] == ["ring", "too-often", "in-a-row"]


def test_the_example_rules_are_valid():
    found = sound_check.read_rules(ROOT / "examples/qa/sound-rules.json")
    assert [group["name"] for group in found["groups"]] and found["accepted"]


def test_the_rules_in_the_manual_are_the_built_in_ones(tmp_path):
    text = (ROOT / "plugin/skills/grea-test/references/声音体检.md").read_text(encoding="utf-8")
    path = tmp_path / "rules.json"
    path.write_text(text.split("```json\n")[1].split("```")[0], encoding="utf-8")
    shown, built_in = sound_check.read_rules(path), sound_check.read_rules()
    assert (shown["limits"], shown["recording"]) == (built_in["limits"], built_in["recording"])
    assert all(f"`{rule}`" in text for rule in sound_check.RULES)
