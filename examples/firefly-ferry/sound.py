#!/usr/bin/env python3
"""Compute the sounds and the music of the game: plain additive synthesis, no samples. create.py calls it for every new project."""
import argparse
from array import array
import math
from pathlib import Path
import random
import wave

RATE = 32000
NOTES = {name: index for index, name in enumerate(('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'))}


def pitch(note):
    return 440 * 2 ** ((NOTES[note[:-1]] + 12 * int(note[-1]) - 57) / 12)


class Track:
    def __init__(self, seconds):
        self.data = [0.0] * int(seconds * RATE)

    def tone(self, at, seconds, start, end=None, level=.3, shape=((1, 1),), attack=.005, fall=4.0, wobble=0.0, wrap=False):
        """A tone that glides from start to end Hz and dies away; shape lists (multiple, share) of its partials."""
        end, count, first, phase = end or start, int(seconds * RATE), int(at * RATE), 0.0
        data, size = self.data, len(self.data)
        for i in range(count):
            place = first + i
            if place >= size:
                if not wrap:
                    break
                place -= size
            t, share = i / RATE, i / count
            phase += 2 * math.pi * start * (end / start) ** share * (1 + wobble * math.sin(34 * t)) / RATE
            gain = level * min(1, t / attack) * math.exp(-fall * share) * min(1, (1 - share) * 12)
            data[place] += gain * sum(part * math.sin(phase * multiple) for multiple, part in shape)

    def noise(self, at, seconds, level=.3, soft=.5, fall=5.0, rise=False, seed=1):
        """Filtered noise; soft from 0 (hiss) to 1 (rumble)."""
        source, low, count, first = random.Random(seed), 0.0, int(seconds * RATE), int(at * RATE)
        for i in range(min(count, len(self.data) - first)):
            share = i / count
            low += (source.uniform(-1, 1) - low) * (1 - soft) ** 2
            self.data[first + i] += level * low / (1 - soft + .2) * (math.sin(math.pi * share) if rise else math.exp(-fall * share) * min(1, i / 60))

    def save(self, path, peak=.8):
        most = max(map(abs, self.data)) or 1
        with wave.open(str(path), 'wb') as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(RATE)
            file.writeframes(array('h', (int(32767 * peak * math.tanh(1.2 * value / most) / math.tanh(1.2)) for value in self.data)).tobytes())


BELL, PLUCK, WARM = ((1, 1), (2.76, .35), (5.4, .12)), ((1, 1), (2, .4), (3, .18), (4, .08)), ((1, 1), (2, .25), (.5, .4))


def effects():
    def make(seconds, *parts):
        track = Track(seconds)
        for kind, *values, options in parts:
            getattr(track, kind)(*values, **options)
        return track

    yield 'tap', make(.12, ('tone', 0, .1, 620, 420, dict(level=.5, shape=PLUCK)), ('noise', 0, .03, dict(level=.2, soft=.3)))
    yield 'window', make(.35, ('noise', 0, .33, dict(level=.5, soft=.72, rise=True)), ('tone', .05, .25, 330, 520, dict(level=.2)))
    yield 'refuse', make(.28, ('tone', 0, .12, 220, 190, dict(level=.5, shape=WARM)), ('tone', .12, .15, 185, 160, dict(level=.5, shape=WARM)))
    yield 'coins', make(.5, *(('tone', i * .05, .3, 1250 + i * 190, None, dict(level=.35, shape=BELL)) for i in range(4)))
    yield 'upgrade', make(.9, *(('tone', i * .08, .6, pitch(n), None, dict(level=.35, shape=BELL)) for i, n in enumerate(('C5', 'E5', 'G5', 'C6'))), ('noise', 0, .5, dict(level=.15, soft=.2, rise=True)))
    yield 'lamp', make(.11, ('tone', 0, .1, 980, 380, dict(level=.4, shape=WARM)), ('noise', 0, .05, dict(level=.15, soft=.1)))
    yield 'hit', make(.12, ('noise', 0, .1, dict(level=.5, soft=.55)), ('tone', 0, .09, 260, 120, dict(level=.35)))
    yield 'critical', make(.24, ('noise', 0, .14, dict(level=.5, soft=.35)), ('tone', 0, .2, 720, 210, dict(level=.5, shape=PLUCK)))
    yield 'parry', make(.2, ('tone', 0, .18, 1500, 1350, dict(level=.4, shape=BELL)))
    yield 'fall', make(.3, ('tone', 0, .27, 520, 130, dict(level=.35, wobble=.04)), ('noise', 0, .28, dict(level=.4, soft=.65)))
    yield 'bite', make(.45, ('tone', 0, .4, 130, 48, dict(level=.8, shape=WARM)), ('noise', 0, .3, dict(level=.6, soft=.6)))
    yield 'lane', make(.2, ('noise', 0, .19, dict(level=.5, soft=.6, rise=True)))
    yield 'skill', make(.8, ('tone', 0, .7, 260, 1040, dict(level=.35, shape=PLUCK, fall=2)), ('tone', .12, .6, 520, 1560, dict(level=.2, shape=BELL)), ('noise', 0, .6, dict(level=.35, soft=.4, rise=True)))
    yield 'heal', make(.8, *(('tone', i * .09, .55, pitch(n), None, dict(level=.3, shape=WARM, attack=.03)) for i, n in enumerate(('G4', 'B4', 'D5', 'G5'))))
    yield 'shield', make(.5, ('tone', 0, .45, 180, 360, dict(level=.5, shape=WARM)), ('tone', .02, .4, 1080, None, dict(level=.2, shape=BELL)))
    yield 'boon', make(1.0, *(('tone', i * .07, .7, pitch(n), None, dict(level=.3, shape=BELL)) for i, n in enumerate(('A4', 'C#5', 'E5', 'A5', 'C#6'))))
    yield 'warning', make(.7, *(('tone', i * .22, .2, 330, 311, dict(level=.5, shape=PLUCK, fall=2)) for i in range(3)))
    yield 'boss', make(1.6, ('tone', 0, 1.5, 98, 92, dict(level=.7, shape=BELL, fall=2.5)), ('tone', .05, 1.4, 196, 185, dict(level=.3, shape=BELL)), ('noise', 0, 1.2, dict(level=.4, soft=.8, rise=True)))
    yield 'victory', make(2.2, *(('tone', at, long, pitch(n), None, dict(level=.3, shape=PLUCK, fall=2.5)) for at, long, n in (
        (0, .25, 'C5'), (.16, .25, 'E5'), (.32, .25, 'G5'), (.5, 1.5, 'C6'), (.5, 1.5, 'E5'), (.5, 1.5, 'G4'), (.8, 1.2, 'G5'))))
    yield 'defeat', make(1.8, *(('tone', i * .28, .9, pitch(n), None, dict(level=.35, shape=WARM, attack=.03)) for i, n in enumerate(('E4', 'D4', 'B3', 'A3'))))
    yield 'star', make(.6, ('tone', 0, .55, 1568, None, dict(level=.4, shape=BELL)), ('tone', .05, .5, 2093, None, dict(level=.3, shape=BELL)))


def music(beat, chords, melody, drums):
    """One loop: pads, broken chords, a melody of (beat, length, note) and soft drums."""
    track = Track(beat * 4 * len(chords))
    for bar, chord in enumerate(chords):
        at = bar * 4 * beat
        for note in chord:
            track.tone(at, 4.4 * beat, pitch(note), level=.07, shape=WARM, attack=.5, fall=1.1, wrap=True)
        track.tone(at, 3.6 * beat, pitch(chord[0]) / 2, level=.16, shape=WARM, attack=.03, fall=2, wrap=True)
        for step in range(8):
            track.tone(at + step * beat / 2, beat * 1.3, pitch(chord[(0, 1, 2, 1, 3, 2, 1, 2)[step] % len(chord)]) * 2, level=.06, shape=PLUCK, fall=5, wrap=True)
        for step in range(8 if drums else 0):
            if step % 4 == 0:
                track.tone(at + step * beat / 2, .25, 105, 46, level=.42, fall=5)
            track.noise(at + step * beat / 2, .05, level=.05 if step % 2 else .03, soft=.05, seed=step)
            if step % 4 == 2:
                track.noise(at + step * beat / 2, .16, level=.14, soft=.35, seed=step)
    for at, long, note in melody:
        track.tone(at * beat, long * beat * 1.5, pitch(note), level=.13, shape=BELL if not drums else PLUCK, attack=.015, fall=3, wobble=.002, wrap=True)
    return track


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    folder = parser.parse_args().output
    folder.mkdir(parents=True, exist_ok=True)
    for name, track in effects():
        track.save(folder / f'{name}.wav')
    home = music(.62, [('A3', 'C4', 'E4', 'G4'), ('F3', 'A3', 'C4', 'E4'), ('C3', 'G3', 'C4', 'E4'), ('G3', 'B3', 'D4', 'G4'), ('A3', 'C4', 'E4', 'G4'), ('F3', 'A3', 'C4', 'F4'), ('D3', 'A3', 'D4', 'F4'), ('E3', 'G#3', 'B3', 'E4')],
                 [(0, 2, 'E5'), (2, 1, 'D5'), (3, 1, 'C5'), (4, 3, 'A4'), (7, 1, 'C5'), (8, 2, 'G5'), (10, 2, 'E5'), (12, 3, 'D5'), (16, 2, 'E5'), (18, 1, 'G5'), (19, 1, 'A5'), (20, 3, 'F5'), (23, 1, 'E5'),
                  (24, 2, 'D5'), (26, 2, 'F5'), (28, 3.5, 'E5')], False)
    home.save(folder / 'music-home.wav', .5)
    battle = music(.44, [('D3', 'A3', 'D4', 'F4'), ('D3', 'A3', 'C4', 'F4'), ('A#3', 'D4', 'F4', 'A4'), ('C3', 'G3', 'C4', 'E4'), ('D3', 'A3', 'D4', 'F4'), ('G3', 'A#3', 'D4', 'G4'), ('A#3', 'D4', 'F4', 'A4'), ('A3', 'C#4', 'E4', 'A4')],
                   [(0, 1, 'D5'), (1, 1, 'F5'), (2, 1.5, 'A5'), (3.5, .5, 'G5'), (4, 1, 'F5'), (5, 1, 'E5'), (6, 2, 'C5'), (8, 1, 'D5'), (9, 1, 'F5'), (10, 2, 'A#5'), (12, 1, 'G5'), (13, 1, 'E5'), (14, 2, 'C5'),
                    (16, 1, 'D5'), (17, .5, 'E5'), (17.5, .5, 'F5'), (18, 2, 'A5'), (20, 1, 'A#5'), (21, 1, 'A5'), (22, 2, 'G5'), (24, 1.5, 'F5'), (25.5, .5, 'G5'), (26, 2, 'A5'), (28, 1, 'E5'), (29, 1, 'C#5'), (30, 2, 'A4')], True)
    battle.save(folder / 'music-battle.wav', .5)
    print(len(list(folder.glob('*.wav'))), 'sounds')


if __name__ == '__main__':
    main()
