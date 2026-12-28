"""Unpack the sounds of FMOD banks, which games ship next to their resource packages, to .wav files."""
import argparse
import array
import importlib.util
import re
import struct
import sys

from grea.contracts.command import Command, command_help
from grea.features.build.release import outcome

SUFFIXES = (".bank", ".fsb")
MAX_SOUND, MAX_TOTAL = 512 * 1024**2, 8 * 1024**3
SHOWN = 40
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def _safe(name, fallback):
    return _UNSAFE.sub("_", name).strip(" .")[:120] or fallback


def _sixteen_bits(wav):
    """A .wav of 32-bit floats, as FMOD decodes most formats, in 16 bits; any other .wav as it is."""
    kind, channels, rate = struct.unpack_from("<HHI", wav, 20)
    if kind != 3:
        return wav
    samples = array.array("f")
    samples.frombytes(wav[44:44 + (len(wav) - 44) // 4 * 4])
    if sys.byteorder != "little":
        samples.byteswap()
    whole = array.array("h", [max(-32768, min(32767, int(value * 32768))) for value in samples])
    if sys.byteorder != "little":
        whole.byteswap()
    data = whole.tobytes()
    return (struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(data), b"WAVE", b"fmt ", 16, 1, channels, rate,
                        rate * channels * 2, channels * 2, 16, b"data", len(data)) + data)


def _decode(block):
    """The sounds of one FSB5 block as .wav bytes, one after the other."""
    import fmod_toolkit
    from fmod_toolkit.fmod import get_pyfmodex_system_instance, pyfmodex

    system, lock = get_pyfmodex_system_instance(2, pyfmodex.flags.INIT_FLAGS.NORMAL)
    with lock:
        sound = system.create_sound(bytes(block), pyfmodex.flags.MODE.OPENMEMORY, exinfo=pyfmodex.structure_declarations.CREATESOUNDEXINFO(
            length=len(block), numchannels=2, defaultfrequency=44100))
        try:
            for i in range(sound.num_subsounds):
                part = sound.get_subsound(i)
                try:
                    if part.get_length(pyfmodex.enums.TIMEUNIT.PCMBYTES) > MAX_SOUND:
                        raise ValueError("the sound is larger than %d bytes" % MAX_SOUND)
                    yield _sixteen_bits(fmod_toolkit.subsound_to_wav(part, False))
                except Exception as error:  # noqa: BLE001 - one bad sound must not lose the rest of the bank
                    yield error
                finally:
                    part.release()
        finally:
            sound.release()


def _extract(args):
    from grea.kernel import fsb5
    from grea.kernel.errors import DevelopmentError, fail
    from grea.kernel.io import new_output, safe, write_json

    if importlib.util.find_spec("fmod_toolkit") is None:
        fail("FMOD_ENVIRONMENT", "fmod_toolkit", "The FMOD decoder is not available in this environment; this command runs in "
             "the managed UnityPy environment", "blocked")
    source = safe(args.source)
    if source.is_file():
        files, base = [source], source.parent
    else:
        files, base = [path for path in source.rglob("*") if path.is_file() and path.suffix.lower() in SUFFIXES], source
    if not files:
        fail("FMOD_SOURCE", str(source), "Expected an FMOD .bank or .fsb file, or a directory that holds some", "blocked")
    output = new_output(args.output, [source])

    sounds, failures, without, written, taken = [], [], [], 0, set()
    for name, path in sorted((path.relative_to(base).as_posix(), path) for path in files):
        folder = "/".join(_safe(part, "_") for part in name.rsplit(".", 1)[0].split("/"))
        try:
            data = path.read_bytes()
            blocks = fsb5.find_blocks(data)
            if not blocks:
                without.append(name)
            for offset, size, count in blocks:
                block = data[offset:offset + size]
                try:
                    titles = fsb5.names(block)
                except fsb5.BankError as error:  # the sounds are still there
                    failures.append(dict(source=name, name=None, reason=str(error)))
                    titles = []
                for i, sound in enumerate(_decode(block)):
                    title = titles[i] if i < len(titles) else "sound_%d" % (i + 1)
                    if isinstance(sound, Exception):
                        failures.append(dict(source=name, name=title, reason="%s: %s" % (type(sound).__name__, str(sound)[:160])))
                        continue
                    written += len(sound)
                    if written > MAX_TOTAL:
                        fail("FMOD_SIZE", str(source), "The sounds take more than %d bytes; extract fewer banks at a time" % MAX_TOTAL, "failed")
                    stem = target = "%s/%s" % (folder, _safe(title, "sound_%d" % (i + 1)))
                    number = 1
                    while target.lower() in taken:  # names repeat, and differ by case only, within one bank
                        number += 1
                        target = "%s~%d" % (stem, number)
                    taken.add(target.lower())
                    file = output / (target + ".wav")
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(sound)
                    channels, rate, speed = struct.unpack_from("<HII", sound, 22)
                    sounds.append(dict(file=target + ".wav", name=title, source=name, channels=channels, frequency=rate,
                                       seconds=round((len(sound) - 44) / max(speed, 1), 3)))
        except DevelopmentError:
            raise
        except (fsb5.BankError, OSError) as error:
            failures.append(dict(source=name, name=None, reason=str(error)))
        except Exception as error:  # noqa: BLE001 - FMOD refuses the bank, for example because it is encrypted
            failures.append(dict(source=name, name=None, reason="%s: %s" % (type(error).__name__, str(error)[:160])))
    status = "partial" if failures else "ok"
    counts = dict(files=len(files), sounds=len(sounds), failed=len(failures), withoutSounds=len(without), bytes=written)
    write_json(output / "fmod-banks.json", dict(schemaVersion=1, status=status, counts=counts, sounds=sounds, failures=failures,
                                                withoutSounds=without))
    return dict(status=status, counts=counts, sounds=sounds[:SHOWN], failures=failures[:SHOWN], withoutSounds=without[:SHOWN],
                report=str(output / "fmod-banks.json")), 0 if status == "ok" else 1


def command():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="An FMOD .bank or .fsb file, or a directory that is searched for them; it is only read")
    parser.add_argument("--output", required=True, help="New directory for the .wav files and the fmod-banks.json report")
    command_help(
        parser,
        inputs=("FMOD Studio .bank files or .fsb files that a game ships beside its resource packages. AudioClip objects "
                "inside Unity bundles are extracted by asset extract-unity-audio instead.",),
        effects=("Reads the source; writes every sound as a 16-bit .wav below a directory named after its bank, under the "
                 "name the bank gives it, and a fmod-banks.json report. A bank built without names gives sound_1, "
                 "sound_2 and so on.",
                 "A bank without sound data, such as the .strings.bank or a bank that only holds events, is listed under "
                 "withoutSounds. Events, mixing and random choices of FMOD Studio are not restored.",),
        conditions=("Exit code 0: every sound found was written; 1: a bank or a sound could not be decoded, see failures; "
                    "an encrypted bank ends up there or under withoutSounds. 3: the source holds no bank.",),
        next_steps=("Listen to a few of the .wav files, and import those the project needs.",),
    )
    return Command("asset", "extract-fmod-banks", (), parser, {}, "Extract the sounds of FMOD .bank and .fsb files as named .wav files.",
                   outcome(_extract))
