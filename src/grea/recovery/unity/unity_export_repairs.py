"""Repairs that a conversion applies by itself, so a converted project does not depend on someone running them later.

`repair_export` runs on one exported candidate with the bundles it came from. `repair_merged` runs on the merged
project, where users, clips, Shaders and reference targets of different batches meet for the first time."""
import importlib.util

from grea.recovery.unity import (unity_clip_paths, unity_merged_curves, unity_missing_references, unity_spine_textures,
                                 unity_tmp_shaders, unity_trimmed_sprites, unity_wave_headers)
from grea.recovery.unity.unity_repair_files import Changes, bundle_files

PARALLEL_FROM = 64  # fewer bundles are read faster than worker processes start
JOBS = 4


def _run(steps):
    """(receipt, summary) of named repairs. A repair that fails is reported and must not cost the whole conversion."""
    receipts, summary, failed, unreadable = {}, {}, [], {}
    for name, repair in steps:
        try:
            receipts[name] = repair()
            summary[name] = receipts[name]["counts"]
            if lost := receipts[name].get("unreadableBundles"):
                unreadable[name] = len(lost)
        except Exception as error:
            failed.append(name)
            receipts[name] = dict(error=f"{type(error).__name__}: {error}"[:500])
    return receipts, dict(summary, **({"failed": failed} if failed else {}),
                          **({"unreadableBundles": unreadable} if unreadable else {}))


def _status(summary):
    return "partial" if "failed" in summary or "unreadableBundles" in summary else "applied"


def repair_export(project, bundles, python=None):
    """(receipt, summary). `bundles` are the original containers of this candidate, `python` the UnityPy provider."""
    changes, steps = Changes(project, write=True), []
    readable = python is not None or importlib.util.find_spec("UnityPy") is not None
    if readable:
        jobs = JOBS if len(bundles) >= PARALLEL_FROM else 1
        # Rebuilt curves still name their node by CRC, so paths come after them.
        steps = [("materialCurves", lambda: unity_merged_curves.restore(changes, bundles, jobs, python)),
                 ("clipPaths", lambda: unity_clip_paths.rebind(changes, bundles, jobs, python)),
                 ("trimmedSprites", lambda: unity_trimmed_sprites.repair(changes, bundles, jobs, True, python))]
    steps.append(("spineTextures", lambda: unity_spine_textures.keep_border_pixels(changes)))
    steps.append(("waveHeaders", lambda: unity_wave_headers.complete(changes)))
    receipts, summary = _run(steps)
    status = _status(summary) if readable else "partial_unitypy_missing"
    return dict(schemaVersion=1, status=status, repairs=receipts), dict(summary, status=status)


def repair_merged(project, directories, baseline, jobs=JOBS, python=None):
    """(receipt, summary). `directories` hold the source bundles of every batch; `baseline` has the resolved packages."""
    changes, bundles = Changes(project, write=True), bundle_files(directories)
    # An Animator may have lost its controller to another batch. The path repair needs that reference to know the users.
    steps = [("missingReferences", lambda: unity_missing_references.rebind(changes, bundles, jobs, python=python)),
             ("materialCurves", lambda: unity_merged_curves.restore(changes, bundles, jobs, python)),
             ("clipPaths", lambda: unity_clip_paths.rebind(changes, bundles, jobs, python))]
    if package := unity_tmp_shaders.find_package(baseline):
        steps.append(("tmpShaders", lambda: unity_tmp_shaders.replace(changes, package)))
    receipts, summary = _run(steps)
    status = _status(summary)
    return dict(schemaVersion=1, status=status, repairs=receipts), dict(summary, status=status, bundles=len(bundles))
