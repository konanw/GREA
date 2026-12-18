"""Extract source-pinned Unity audio without guessing codecs from address names."""
import argparse
import hashlib

from grea.kernel.io import new_output, write_json
from grea.recovery.layout import LayoutPlanner
from grea.recovery.unity.unity_source_formats import load as load_unity_source


def audio_extension(raw):
    if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return ".wav"
    if raw[:4] == b"OggS":
        return ".ogg"
    if raw[:4] == b"fLaC":
        return ".flac"
    if len(raw) >= 12 and raw[4:8] == b"ftyp":
        return ".m4a"
    raise ValueError("Unsupported or empty audio payload; preserve source evidence")


def extract(args):
    import UnityPy
    from .pinned_bundles import pinned_bundles
    manifest, sources = pinned_bundles(args.manifest, args.expected_manifest)
    out = new_output(args.output, [manifest, *(p for p, _ in sources)])
    planner = LayoutPlanner("unity"); records = []; failures = []; identities = {}; written = 0
    for path, source in sources:
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != source["sha256"]:
            raise ValueError("Audio source changed during extraction")
        env = load_unity_source(data)
        found = 0
        addresses = {}
        for obj in env.objects:
            if obj.type.name == "AssetBundle":
                for address, info in obj.read().m_Container:
                    addresses.setdefault(info.asset.path_id, address)
        for obj in env.objects:
            if obj.type.name != "AudioClip":
                continue
            found += 1
            identity = obj.assets_file.name.lower() + ":" + str(obj.path_id)
            source_sha = hashlib.sha256(obj.get_raw_data()).hexdigest()
            if identity in identities:
                if identities[identity] != source_sha:
                    raise ValueError("Conflicting serialized audio object identity")
                continue
            identities[identity] = source_sha
            try:
                clip = obj.read(); samples = clip.samples
                if len(samples) != 1:
                    raise ValueError("Expected one independently addressable audio stream")
                payload = next(iter(samples.values())); ext = audio_extension(payload)
                written += len(payload)
                if len(payload) > 128*1024**2 or written > 2*1024**3:
                    raise ValueError("Extracted audio exceeds output byte budget")
                target = planner.path(identity, "cc.AudioClip", ext, metadata={"sourceName": clip.m_Name})
                file = out / target; file.parent.mkdir(parents=True, exist_ok=True); file.write_bytes(payload)
                records.append(dict(identity=identity, sourceBundleSha256=source["sha256"], sourceObjectSha256=source_sha,
                    name=clip.m_Name, target=target, sha256=hashlib.sha256(payload).hexdigest(), bytes=len(payload),
                    channels=clip.m_Channels, frequency=clip.m_Frequency, length=clip.m_Length,
                    sourceCompression=clip.m_CompressionFormat, sourceLoadType=clip.m_LoadType,
                    preloadAudioData=bool(clip.m_PreloadAudioData), loadInBackground=bool(clip.m_LoadInBackground),
                    address=addresses.get(obj.path_id), native="not_run", routing="not_verified"))
            except (ValueError, RuntimeError, NotImplementedError) as error:
                failures.append(dict(identity=identity, sourceBundleSha256=source["sha256"], reason=str(error)))
        if not found:
            failures.append(dict(sourceBundleSha256=source["sha256"], reason="No AudioClip in requested bundle"))
    receipt = dict(schemaVersion=1, status="partial" if failures else "extracted", sourceManifestSha256=args.expected_manifest,
                   records=records, failures=failures, bundleCount=len(sources), objectCount=len(identities),
                   exported=len(records), bytes=written, native="not_run", routing="not_verified")
    write_json(out / "audio-extraction.json", receipt)
    return dict(status=receipt["status"], report=str(out / "audio-extraction.json"), exported=len(records), failures=len(failures), native="not_run")


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for flag in ("manifest", "expected-manifest", "output"):
        parser.add_argument("--" + flag, required=True)
    return Command("asset", "extract-unity-audio", (), parser, {"command":"asset", "action":"extract-unity-audio"},
                   "Extract pinned AudioClip payloads with codec-aware paths and source identities.",
                   structured(lambda args: development_result(args, operation=extract)))
