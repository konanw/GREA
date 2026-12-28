"""What a sound file is like, measured from its samples: how long and how loud, whether one pitch stands out, whether it
is clipped, and whether it starts or ends with a step.

Plain Python on purpose: GREA has no numpy. WAV files are read directly, everything else through ffmpeg. The numbers say
which sounds to listen to. They cannot say whether a sound is pleasant or fits."""
from array import array
import cmath
from functools import lru_cache
import io
import math
import subprocess
import sys

FULL = 32767
LONGEST = 600      # seconds of one file that are looked at
WINDOW = 1.5       # seconds in which a pitch is looked for, around the loudest moment
EAR = .2           # seconds over which an ear adds up loudness; a shorter sound seems quieter than its peak
BLOCK = .004       # seconds of one step when the audible part is looked for
AUDIBLE = .02      # share of the peak below which the start and the end do not count as audible
SHELF, AROUND = 50, 10   # hertz of one step of the spectrum, and the steps on each side a peak is compared with
LOWEST_TONE = 40   # hertz; below it a phone plays nothing
HIGH = 3000        # hertz from which a sound that is heard all the time gets sharp
TAIL = .0002       # seconds before the end that must be nearly silent; one sample alone can cross zero by chance
PLATEAU, STEP = 3, 64    # samples in a row at full scale that make a flat top, and the jump that leads to it


class Unreadable(ValueError):
    """The file holds no sound that can be decoded."""


# ---------- reading ----------

def sixteen(data, kind, bits):
    """16-bit samples of the PCM bytes of a WAV file."""
    if kind == 3 and bits in (32, 64):
        values = array("f" if bits == 32 else "d", data)
        if sys.byteorder == "big":
            values.byteswap()
        return array("h", (max(-FULL - 1, min(FULL, round(value * FULL))) if value == value else 0 for value in values))
    if kind != 1 or bits not in (8, 16, 24, 32):
        raise Unreadable(f"unsupported WAV format {kind} with {bits} bits")
    if bits == 8:
        return array("h", (FULL if value == 255 else (value - 128) * 256 for value in data))
    if bits > 16:  # the two upper bytes of every sample
        width, short = bits // 8, bytearray(len(data) // (bits // 8) * 2)
        short[0::2], short[1::2] = data[width - 2::width], data[width - 1::width]
        data = short
    values = array("h", bytes(data))
    if sys.byteorder == "big":
        values.byteswap()
    return values


def wav_header(stream):
    """(kind, channels, rate, bits, bytes of sound) of a WAV stream, which then stands at its first sample."""
    head = stream.read(12)
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:] != b"WAVE":
        raise Unreadable("not a WAV file")
    shape = None
    while len(chunk := stream.read(8)) == 8:
        name, size = chunk[:4], int.from_bytes(chunk[4:], "little")
        if name == b"data":
            if shape is None:
                raise Unreadable("the WAV file does not state its format")
            return *shape, size
        body = stream.read(size + size % 2)
        if name == b"fmt " and len(body) >= 16:
            kind, channels, rate = (int.from_bytes(body[at:at + size], "little") for at, size in ((0, 2), (2, 2), (4, 4)))
            if kind == 0xFFFE and len(body) >= 26:
                kind = int.from_bytes(body[24:26], "little")
            shape = kind, channels, rate, int.from_bytes(body[14:16], "little")
            if not channels or not rate or not shape[3]:
                raise Unreadable("the WAV file states an impossible format")
    raise Unreadable("the WAV file has no sound data")


def _channels(stream, seconds=LONGEST):
    kind, count, rate, bits, size = wav_header(stream)
    frame = count * bits // 8
    data = stream.read(min(size, int(seconds * rate) * frame))
    values = sixteen(data[:len(data) // frame * frame], kind, bits)
    return rate, [values[index::count] for index in range(count)], size // frame / rate


def decode(path, ffmpeg):
    """(rate, 16-bit samples of each channel, seconds). ``ffmpeg`` is its path, or None when only plain WAV files can be read."""
    if path.suffix.lower() == ".wav":
        try:
            with path.open("rb") as stream:
                return _channels(stream)
        except Unreadable:  # a WAV file can hold a compressed sound; ffmpeg knows more formats
            if ffmpeg is None:
                raise
    elif ffmpeg is None:
        raise Unreadable("ffmpeg is needed to read it")
    try:
        done = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0", "-t", str(LONGEST), "-c:a", "pcm_s16le", "-bitexact",
                               "-f", "wav", "-"], capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
    except subprocess.TimeoutExpired as error:
        raise Unreadable("ffmpeg needed more than 300 seconds") from error
    if done.returncode or not done.stdout:
        said = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise Unreadable(said[-1][:200] if said else "ffmpeg found no sound in it")
    rate, channels, _ = _channels(io.BytesIO(done.stdout))  # a pipe has no length in its header
    return rate, channels, len(channels[0]) / rate


# ---------- spectrum ----------

@lru_cache(maxsize=32)
def _turns(size):
    return [cmath.exp(-2j * cmath.pi * index / size) for index in range(size // 2)]


def _fourier(values):
    size = len(values)
    if size == 4:
        a, b, c, d = values
        return [a + c + (b + d), a - c - 1j * (b - d), a + c - (b + d), a - c + 1j * (b - d)]
    even, odd = _fourier(values[0::2]), _fourier(values[1::2])
    odd = [turn * value for turn, value in zip(_turns(size), odd)]
    return [a + b for a, b in zip(even, odd)] + [a - b for a, b in zip(even, odd)]


def _real(values, size):
    """The first size // 2 + 1 steps of the transform of real values, filled up with silence to ``size``."""
    half = size // 2
    values = [*values, *[0.0] * (size - len(values))]
    mixed = _fourier([complex(a, b) for a, b in zip(values[0::2], values[1::2])])
    mixed.append(mixed[0])
    mirror = [value.conjugate() for value in reversed(mixed)]
    return [(a + b) / 2 - turn * (a - b) for a, b, turn in zip(mixed, mirror, _halves(size))]


@lru_cache(maxsize=32)
def _halves(size):
    return [.5j * turn for turn in (*_turns(size), -1)]


def _power(values, size):
    """Power of real samples in size // 2 + 1 steps from 0 to half the sample rate. ``size`` is a power of two."""
    return [value.real * value.real + value.imag * value.imag for value in _real(values, size)]


def _alike(power, count):
    """How much a sound is like itself after 0 to ``count`` - 1 samples; 1 is the same. The power must be of twice its length."""
    found = _real([*power, *power[-2:0:-1]], 2 * len(power) - 2)
    return [value.real / found[0].real for value in found[:count]]


def _size(length):
    return 1 << max(12, math.ceil(math.log2(max(1, length))))


# ---------- what is measured ----------

def decibels(share):
    return 20 * math.log10(share) if share > 0 else -120.0


def _audible(values, rate):
    """(first, end) of the part between the silence before and after a sound."""
    step = max(1, round(rate * BLOCK))
    levels = [sum(map(abs, values[at:at + step])) / len(values[at:at + step]) for at in range(0, len(values), step)]
    least = max(map(abs, values)) * AUDIBLE
    heard = [index for index, level in enumerate(levels) if level > least] or [levels.index(max(levels))]
    return heard[0] * step, min(len(values), (heard[-1] + 1) * step)


def _loudest(values, length):
    """Start of the ``length`` samples with the most energy, in steps of a tenth of it."""
    if len(values) <= length:
        return 0
    step = max(1, length // 10)
    energy = [sum(value * value for value in values[at:at + step]) for at in range(0, len(values), step)]
    sums = [sum(energy[at:at + 10]) for at in range(max(1, len(energy) - 9))]
    return min(sums.index(max(sums)) * step, len(values) - length)


@lru_cache(maxsize=32)
def _ear(size, rate):
    """How strongly an ear hears each step of a spectrum (A weighting), as a factor of its power."""
    found = []
    for index in range(size // 2 + 1):
        tone = (index * rate / size) ** 2
        weight = 12194 ** 2 * tone ** 2 / ((tone + 20.6 ** 2) * math.sqrt((tone + 107.7 ** 2) * (tone + 737.9 ** 2)) * (tone + 12194 ** 2))
        found.append((weight * 1.2589) ** 2)
    return found


def loudness(values, rate):
    """Loudness in decibels of the loudest fifth of a second, as an ear weighs high and low sounds; 0 is a full square wave."""
    length = max(1, round(rate * EAR))
    start = _loudest(values, length)
    size = _size(length)
    power = _power(values[start:start + length], size)
    weighed = sum(value * weight for value, weight in zip(power, _ear(size, rate)))
    return 10 * math.log10(max(weighed * 2 / size / length / FULL ** 2, 1e-12))


def tone(values, rate):
    """Whether one pitch stands out of a sound.

    spike: decibels by which the highest peak of the spectrum stands above its surroundings; hertz: where that is;
    pitch: likeness of the sound to itself one period later, 0 to 1; high: share of the energy above 3 kHz.
    A bell has both a high spike and a high pitch. A growl or a thump has only one of them, noise has neither."""
    length = round(rate * WINDOW)
    start = _loudest(values, length)
    values = values[start:start + length]
    mean = sum(values) / len(values)
    size = _size(2 * len(values))
    power = _power([value - mean for value in values], size)
    shelves = {}
    for index, value in enumerate(power):
        hertz = index * rate / size
        if hertz > LOWEST_TONE:
            shelves.setdefault(int(hertz // SHELF), []).append(value)
    levels = [sum(shelf) / len(shelf) for shelf in shelves.values()]
    top = levels.index(max(levels))
    around = sorted(levels[max(0, top - AROUND):top + AROUND + 1])
    middle, whole = around[len(around) // 2], sum(map(sum, shelves.values()))
    if not whole:  # a constant level, or a single sample
        return dict(spike=0.0, hertz=0, pitch=0.0, high=0.0)
    spike = 10 * math.log10(levels[top] / middle) if middle > 0 else 99.0
    alike = _alike(power, len(values))
    dip = next((index for index, value in enumerate(alike) if value < 0), 1)
    return dict(spike=round(min(spike, 99.0), 1), hertz=round((min(shelves) + top + .5) * SHELF),
                pitch=round(max(0.0, max(alike[dip:len(values) // 2], default=0.0)), 2),
                high=round(sum(sum(shelf) for at, shelf in shelves.items() if at * SHELF >= HIGH) / whole, 2))


def flat_tops(values):
    """Places where the wave is cut off at full scale. A deep sound can touch full scale smoothly; a cut one jumps to it."""
    places, index, size = [], 0, len(values)
    for start in range(0, size, 4096):
        block = values[start:start + 4096]
        if max(block) < FULL - 1 and min(block) > 1 - FULL:
            continue
        index = max(index, start)
        while index < min(start + 4096, size):
            if abs(values[index]) < FULL - 1:
                index += 1
                continue
            first, sign = index, values[index] > 0
            while index < size and abs(values[index]) >= FULL - 1 and (values[index] > 0) == sign:
                index += 1
            steps = [abs(values[first] - values[at]) for at in (first - 1, index) if 0 <= at < size]
            if index - first >= PLATEAU and max(steps, default=0) >= STEP:
                places.append(first)
    return places


def measure(path, ffmpeg):
    """Everything about one file. ``empty`` instead of the rest when nothing is audible in it."""
    if not path.stat().st_size:
        return dict(seconds=0, empty="the file has no bytes")
    rate, channels, seconds = decode(path, ffmpeg)
    if not len(channels[0]):
        return dict(seconds=0, empty="the file has no samples")
    peak = max(max(map(abs, values)) for values in channels)
    if decibels(peak / FULL) < -70:
        return dict(seconds=round(seconds, 3), empty="the file is silent")
    values = max(channels, key=lambda one: sum(map(abs, one)))  # a mean of both would lose what is opposite on the two sides
    first, end = _audible(values, rate)
    tail, ends = max(3, round(rate * TAIL)), max(8, round(rate * .003))
    near = [abs(a - b) for part in (values[:ends], values[-ends:]) for a, b in zip(part, part[1:])]
    return dict(seconds=round(seconds, 3), audible=round((end - first) / rate, 3), peak=round(decibels(peak / FULL), 1), loudness=round(loudness(values[first:end], rate), 1),
                **tone(values[first:end], rate), flatTops=sum(len(flat_tops(one)) for one in channels),
                start=round(abs(values[0]) / FULL, 3), end=round(max(map(abs, values[-tail:])) / FULL, 3),
                seam=round(max(0, abs(values[0] - values[-1]) - max(near, default=0)) / FULL, 3))
