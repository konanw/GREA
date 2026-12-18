"""Read external texture tokens from pinned local Unity bundles with the UnityPy provider."""
import concurrent.futures
import subprocess
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from grea.kernel.conversion_inputs import pinned_file
from grea.kernel.errors import fail
from grea.kernel.io import load, read, safe, write_json
from grea.recovery.sources.unity_worker import PROVIDER_VERSION, texture_payload
from grea.recovery.unity.unity_source_formats import load as load_unity_source

TEXTURE_REPORT_LIMIT = 32 * 1024**2


def texture_keys(typed):
    if (typed.get("m_StreamData") or {}).get("size"):
        return ()
    token = texture_payload(typed)
    if token["kind"] != "external-key-token-candidate":
        return ()
    # Bare keys identify 8x8 ASTC. Bucket names come from the cache inventory,
    # and are not inferred from the texture dimensions.
    families = ("astc", "dds") if token["blockSizeHint"] is not None else ("astc",)
    return tuple((token["key"] + ".txt", family) for family in families)


def _scan(row):
    import UnityPy

    # UnityPy can resolve missing external references via paths from the bundle.
    # Reading Texture2D TypeTrees only needs the supplied container bytes.
    path = pinned_file(Path.cwd(), row)
    keys, errors = set(), 0
    try:
        environment = load_unity_source(path.read_bytes())
        for obj in environment.objects:
            if obj.type.name == "Texture2D":
                try:
                    keys.update(texture_keys(obj.read_typetree()))
                except (ValueError, TypeError, AttributeError, KeyError, IndexError, OSError, EOFError):
                    errors += 1
    except Exception as error:
        return [], dict(path=str(path), error=type(error).__name__)
    return sorted(keys), dict(path=str(path), unreadableTextures=errors) if errors else None


def scan_with_provider(bundles, directory, python, budget):
    request = directory / "texture-scan-input.json"
    result = directory / "texture-scan.json"
    write_json(request, bundles)
    python = Path(python or sys.executable).absolute()
    safe(python.parent)
    with (directory / "texture-scan.log").open("xb") as log:
        try:
            subprocess.run([str(python), "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), str(request), str(result)],
                           cwd=directory, stdout=log, stderr=subprocess.STDOUT, timeout=budget, check=True)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            fail("CONVERSION_TEXTURE_SCAN_FAILED", log.name, str(error))
    body = load(read(result, max_bytes=TEXTURE_REPORT_LIMIT))
    return body["tokens"], body["errors"]


def main(request, result):
    import UnityPy

    if UnityPy.__version__ != PROVIDER_VERSION:
        raise ValueError(f"Expected UnityPy {PROVIDER_VERSION}")
    keys, errors = set(), []
    bundles = load(read(request))
    with concurrent.futures.ProcessPoolExecutor(max_workers=min(8, len(bundles))) as pool:
        for tokens, error in pool.map(_scan, bundles, chunksize=8):
            keys.update(tuple(token) for token in tokens)
            if error:
                errors.append(error)
    write_json(Path(result), dict(tokens=sorted(keys), errors=errors))


if __name__ == "__main__":
    main(*sys.argv[1:])
