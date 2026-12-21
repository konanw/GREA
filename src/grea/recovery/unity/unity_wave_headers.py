"""Write the lengths that are missing in exported WAV files.

The asset exporter streams a decoded ADPCM or PCM clip and leaves the two lengths of the header at zero. Many programs
play such a file, but Unity imports it as a clip without sound and only writes an error to its log."""
import struct


def completed(raw):
    """The file with its lengths, or None when they are there already or the file is not such an export."""
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE" or struct.unpack_from("<I", raw, 4)[0]:
        return None
    at = 12
    while at + 8 <= len(raw):
        name, size = raw[at:at + 4], struct.unpack_from("<I", raw, at + 4)[0]
        if name == b"data":
            # The sound is the rest of the file; only a last chunk may have had no length yet.
            return None if size or at + 8 == len(raw) else (
                raw[:4] + struct.pack("<I", len(raw) - 8) + raw[8:at + 4] + struct.pack("<I", len(raw) - at - 8) + raw[at + 8:])
        at += 8 + size + (size & 1)
    return None


def complete(changes):
    records, files = [], 0
    for path in sorted((changes.project / "Assets").rglob("*.wav")):
        files += 1
        raw = path.read_bytes()
        if (new := completed(raw)) is not None:
            records.append(changes.replace(path, raw, new))
    return dict(counts=dict(files=files, changed=len(records)), records=records)
