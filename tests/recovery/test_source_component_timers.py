"""Component timers kept in the framework's Timers behave as the scene lifecycle's own timers did."""
import math
from pathlib import Path

import pytest

from recovery.code.js.test_code_draft_environment import compile_check

ROOT = Path(__file__).resolve().parents[2]
WRAPPER = ROOT / 'src/grea/recovery/targets/SourceComponentTimers.cs'
TIMERS = ROOT / 'tools/unity/framework/packages/com.grea.framework/Runtime/Game/Contracts/Timers.cs'
NAN, INF = float('nan'), float('inf')

# (frame, operation, owner, callback, interval, repeat, delay). Frames advance by DT; operations run before the frame.
DT = 0.25
SCRIPT = [
    (0, 'schedule', 'a', 'every', 0.5, NAN, 0),        # repeats forever
    (0, 'schedule', 'a', 'once', 0, 0, 0.6),           # scheduleOnce
    (0, 'schedule', 'b', 'three', 0.25, 2, 0),         # 1 + 2 firings
    (0, 'schedule', 'b', 'neg', 0.25, -INF, 0),        # any negative repeat fires once
    (0, 'schedule', 'b', 'half', 0.25, -0.5, 0.3),
    (0, 'schedule', 'b', 'frac', 0, 1.5, 0),           # 1.5 extra firings: three in all
    (0, 'schedule', 'c', 'boom', 0.25, NAN, 0),        # throws each time, keeps its schedule
    (0, 'schedule', 'c', 'killer', 0.5, NAN, 0),       # cancels c.victim, which comes after it
    (0, 'schedule', 'c', 'victim', 0.5, NAN, 0),
    (2, 'schedule', 'a', 'every', 0.25, 0, 0),         # again: only the interval changes
    (3, 'disable', 'a', None, 0, 0, 0),
    (6, 'enable', 'a', None, 0, 0, 0),
    (8, 'cancel', 'b', None, 0, 0, 0),                 # every timer of b
    (9, 'cancel', 'a', 'every', 0, 0, 0),
]
FRAMES = 12


def reference():
    """The scene lifecycle's timers before they moved to the framework, as they were written."""
    timers, log, enabled = [], [], {'a': True, 'b': True, 'c': True}

    def schedule(owner, callback, interval, repeat, delay):
        if math.isnan(interval):
            interval = 0
        existing = next((t for t in timers if t['owner'] == owner and t['callback'] == callback), None)
        if existing:
            existing['interval'] = interval
            return
        timers.append(dict(owner=owner, callback=callback, elapsed=-1, interval=interval,
                           remaining=INF if math.isnan(repeat) else repeat + 1, delay=delay if delay > 0 else 0))

    def cancel(owner, callback):
        timers[:] = [t for t in timers if not (t['owner'] == owner and (callback is None or t['callback'] == callback))]

    for frame in range(FRAMES):
        for at, op, owner, callback, interval, repeat, delay in SCRIPT:
            if at != frame:
                continue
            if op == 'schedule':
                schedule(owner, callback, interval, repeat, delay)
            elif op == 'cancel':
                cancel(owner, callback)
            else:
                enabled[owner] = op == 'enable'
        for t in list(timers):
            if not enabled[t['owner']] or t not in timers:
                continue
            if t['elapsed'] < 0:
                t['elapsed'] = 0
                continue
            t['elapsed'] += DT
            if t['elapsed'] < (t['delay'] if t['delay'] > 0 else t['interval']):
                continue
            if t['callback'] == 'boom':
                log.append(f'{frame} error c')
            else:
                log.append(f'{frame} {t["owner"]}.{t["callback"]} {t["elapsed"]:g}')
                if t['callback'] == 'killer':
                    cancel('c', 'victim')
            t['elapsed'] = t['elapsed'] - t['delay'] if t['delay'] > 0 else 0
            t['delay'] = 0
            t['remaining'] -= 1
            if t['remaining'] <= 0 and t in timers:
                timers.remove(t)
    return log


def number(value):
    return 'double.NaN' if math.isnan(value) else 'double.NegativeInfinity' if value == -INF else repr(float(value))


def test_component_timers_match_the_lifecycle_timers_they_replace(tmp_path):
    if not __import__('shutil').which('dotnet'):
        pytest.skip('dotnet SDK unavailable')
    steps = []
    for at, op, owner, callback, interval, repeat, delay in SCRIPT:
        key = 'null' if callback is None else f'Key("{callback}")'
        if op == 'schedule':
            steps.append(f'if (frame == {at}) Schedule("{owner}", "{callback}", {number(interval)}, {number(repeat)}, {number(delay)});')
        elif op == 'cancel':
            steps.append(f'if (frame == {at}) Grea.SourceComponentTimers.Cancel(Owner("{owner}"), {key});')
        else:
            steps.append(f'if (frame == {at}) enabled["{owner}"] = {str(op == "enable").lower()};')
    harness = '''using System; using System.Collections.Generic;
public static class Observe {
    static readonly Dictionary<string, object> owners = new Dictionary<string, object>(), keys = new Dictionary<string, object>();
    static readonly Dictionary<string, bool> enabled = new Dictionary<string, bool> { {"a", true}, {"b", true}, {"c", true} };
    static readonly List<string> log = new List<string>();
    static int frame;
    // Owners and callbacks are objects compared by identity, as source components and functions are.
    static object Owner(string name) { if (!owners.TryGetValue(name, out var o)) owners[name] = o = new object(); return o; }
    static object Key(string name) { if (!keys.TryGetValue(name, out var k)) keys[name] = k = new object(); return k; }
    static string NameOf(object owner) { foreach (var p in owners) if (p.Value == owner) return p.Key; return "?"; }
    static void Schedule(string owner, string callback, double interval, double repeat, double delay) =>
        Grea.SourceComponentTimers.Schedule(Owner(owner), Key(callback), elapsed => {
            if (callback == "boom") throw new InvalidOperationException("boom");
            log.Add(frame + " " + owner + "." + callback + " " + elapsed.ToString("G", System.Globalization.CultureInfo.InvariantCulture));
            if (callback == "killer") Grea.SourceComponentTimers.Cancel(Owner("c"), Key("victim"));
        }, interval, repeat, delay);
    public static object Run() {
        for (frame = 0; frame < FRAMES; frame++) {
            STEPS
            Grea.SourceComponentTimers.Advance(DT, owner => enabled[NameOf(owner)], (owner, error) => log.Add(frame + " error " + NameOf(owner)));
        }
        return log;
    }
}'''.replace('STEPS', '\n            '.join(steps)).replace('FRAMES', str(FRAMES)).replace('DT', repr(DT))
    files = {'Timers.cs': TIMERS.read_bytes(), 'SourceComponentTimers.cs': WRAPPER.read_bytes(), 'Observe.cs': harness.encode()}
    expected = reference()
    # The script reaches every rule: forever, once, counted, negative and fractional repeats, rescheduling, a
    # disabled owner, a failing timer, and cancellation from another timer and by owner.
    assert any(' a.once ' in line for line in expected) and any('error c' in line for line in expected)
    assert not any('c.victim' in line for line in expected[expected.index(next(l for l in expected if 'c.killer' in l)):])
    assert compile_check(tmp_path, files, 'System', 'Observe.Run()') == expected
