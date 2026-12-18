"""Commands that check and repair a project converted before `source convert` applied these repairs itself.

Every command plans by default. `--apply` writes the project and keeps the original files under `before/`."""
import argparse

from grea.kernel.io import new_output, safe, write_json


def _project(args):
    project = safe(args.project)
    if not (project / "Assets").is_dir():
        raise ValueError("A Unity project with Assets/ is required")
    return project


def _operation(report, repair, bundles):
    from grea.providers import unitypy_python
    from grea.recovery.unity.unity_repair_files import Changes, bundle_files

    def run(args):
        project = _project(args)
        directories = [safe(d) for d in args.bundles] if bundles else []
        out = new_output(args.output, [project, *directories])
        changes = Changes(project, args.apply, out / "before")
        receipt = repair(changes, args, *([bundle_files(directories, args.include), unitypy_python()] if bundles else []))
        unreadable = receipt.get("unreadableBundles") or ()
        status = "partial" if unreadable else "applied" if args.apply else "planned"
        write_json(out / report, dict(schemaVersion=1, status=status, applied=args.apply, project=str(project), **receipt,
                                      native="not_run", visual="not_run"))
        return dict(status=status, applied=args.apply, report=str(out / report), counts=receipt["counts"], native="not_run",
                    **{key: len(receipt[key]) for key in ("unreadableBundles", "skippedAssets", "unresolved") if key in receipt})
    return run


def _repair_command(action, description, report, repair, bundles=True, extend=None):
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Converted Unity project to check")
    if bundles:
        parser.add_argument("--bundles", action="append", required=True,
                            help="Directory of the source AssetBundles the project was converted from (repeatable)")
        parser.add_argument("--include", default="*", help="File name pattern of the bundles to read (default: all)")
        parser.add_argument("--jobs", type=int, default=4, help="Processes that read bundles")
    if extend:
        extend(parser)
    parser.add_argument("--output", required=True, help=f"New directory for {report} and the original files")
    parser.add_argument("--apply", action="store_true", help="Write the project (originals kept under before/)")
    operation = _operation(report, repair, bundles)
    return Command("asset", action, (), parser, {"command": "asset", "action": action}, description,
                   structured(lambda a: development_result(a, operation=operation)))


def _renamed(value):
    new, mark, old = value.partition("=")
    if not new or not mark:
        raise argparse.ArgumentTypeError("expected PROJECT_SUFFIX=SOURCE_SUFFIX")
    return new, old


def _tmp_shaders(changes, args):
    from grea.recovery.unity import unity_tmp_shaders

    package = unity_tmp_shaders.find_package(changes.project)
    if package is None:
        raise ValueError(f"{unity_tmp_shaders.PACKAGE} 2.x with '{unity_tmp_shaders.RESOURCES}' is not resolved in this "
                         "project; open it in Unity 6 once")
    return unity_tmp_shaders.replace(changes, package)


def _check(args):
    from grea.providers import unitypy_python
    from grea.recovery.unity.unity_conversion_check import check

    project, directories = _project(args), [safe(d) for d in args.bundles]
    out = new_output(args.output, [project, *directories])
    checks = check(project, args.source_version, directories, args.jobs, unitypy_python() if directories else None)
    found = sorted(name for name, row in checks.items() if row["status"] == "found")
    skipped = sorted(name for name, row in checks.items() if row["status"] == "not_checked")
    missing = sorted(name for name in skipped if checks[name].get("cause") != "no-content")
    report = out / "conversion-check.json"
    # Nothing of any kind to read is no pass. A kind of content the project does not have is only listed; a check that
    # lacks an input it needs leaves the result partial.
    status = "not_checked" if len(skipped) == len(checks) else "partial" if found or missing else "clean"
    write_json(report, dict(schemaVersion=1, status=status, project=str(project), projectWritten=False, found=found,
                            notChecked=skipped, missingInput=missing, checks=checks, native="not_run", visual="not_run"))
    return dict(status=status, report=str(report), found=found, notChecked=skipped, missingInput=missing, checks=checks,
                native="not_run")


def _check_command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Converted Unity project; it is only read")
    parser.add_argument("--source-version", action="append", default=[],
                        help="Full Unity version of the source, e.g. 2021.3.30f1; also checks exporter zeros (repeatable)")
    parser.add_argument("--bundles", action="append", default=[],
                        help="Directory of source AssetBundles; also checks flattened atlas Sprites (repeatable)")
    parser.add_argument("--jobs", type=int, default=4, help="Processes that read bundles")
    parser.add_argument("--output", required=True, help="New directory for conversion-check.json")
    return Command("asset", "check-conversion", (), parser, {"command": "asset", "action": "check-conversion"},
                   "Find silent conversion defects in a Unity project and name the command that repairs each.",
                   structured(lambda a: development_result(a, operation=_check)))


def commands():
    from grea.recovery.unity import (unity_clip_paths, unity_layout_limits, unity_merged_curves, unity_missing_references,
                                     unity_shader_variants, unity_spine_textures, unity_trimmed_sprites)

    yield _check_command()
    yield _repair_command(
        "repair-trimmed-sprites", "Restore full rects of tight-packed atlas Sprites flattened to their trimmed region.",
        "trimmed-sprites.json",
        lambda changes, args, bundles, python: unity_trimmed_sprites.repair(
            changes, bundles, args.jobs, args.allow_beyond_atlas, python),
        extend=lambda parser: parser.add_argument("--allow-beyond-atlas", action="store_true",
                                                  help="Also repair packed Sprites whose full rect crosses the atlas edge"))
    yield _repair_command(
        "rebind-animation-paths", "Reconnect AnimationClip paths that a conversion lost or whose nodes it renamed.",
        "animation-paths.json", lambda changes, args, bundles, python: unity_clip_paths.rebind(changes, bundles, args.jobs, python))
    yield _repair_command(
        "restore-material-curves", "Rebuild material property curves that an export merged under a placeholder name.",
        "material-curves.json", lambda changes, args, bundles, python: unity_merged_curves.restore(changes, bundles, args.jobs, python))
    yield _repair_command(
        "keep-shader-variants", "Keep Shader variants that only code enables at run time, such as UI rect clipping.",
        "shader-variants.json", lambda changes, args: unity_shader_variants.declare_runtime_variants(changes), bundles=False)
    yield _repair_command(
        "keep-spine-border-pixels", "Stop Unity from spreading colour into the transparent border of Spine atlas pages.",
        "spine-textures.json", lambda changes, args: unity_spine_textures.keep_border_pixels(changes), bundles=False)
    yield _repair_command(
        "rebind-missing-references",
        "Reconnect references a conversion lost because the target bundle was not converted with it.",
        "missing-references.json",
        lambda changes, args, bundles, python: unity_missing_references.rebind(changes, bundles, args.jobs, args.renamed, python),
        extend=lambda parser: parser.add_argument(
            "--renamed", action="append", type=_renamed, default=[], metavar="PROJECT=SOURCE",
            help="File name suffix the project changed, e.g. Window=UI for FooWindow.prefab made from FooUI.prefab (repeatable)"))
    yield _repair_command(
        "use-package-tmp-shaders",
        "Replace recovered TextMesh Pro Shaders whose mesh layout the installed package no longer writes.",
        "tmp-shaders.json", _tmp_shaders, bundles=False)
    yield _repair_command(
        "keep-layout-sizes", "Turn off the maximum layout size of ugui 2.6, which collapses interfaces made for an older ugui.",
        "layout-sizes.json",
        lambda changes, args: unity_layout_limits.keep_sizes(changes, args.destination), bundles=False,
        extend=lambda parser: parser.add_argument("--destination", default=unity_layout_limits.DESTINATION,
                                                  help="Project path of the C# file to add (default: %(default)s)"))
