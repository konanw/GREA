"""Find silent conversion defects in a finished Unity project. The project is only read.

None of these defects raises an error in the Editor or the Player: the animation, effect, image or text is simply wrong.
Most are visible in the serialized project alone. Two need more: exporter zeros need the source Unity version, and
flattened Sprites need the source bundles. A check with nothing of its kind to read is not_checked, never clean.
Its ``cause`` tells a project without such content (``no-content``) from a check that lacks an input it needs
(``needs-input``)."""
NO_CONTENT, NEEDS_INPUT = "no-content", "needs-input"
from collections import Counter

from grea.recovery.unity import (unity_clip_paths, unity_field_defaults, unity_layout_limits, unity_merged_curves,
                                 unity_missing_references, unity_shader_variants, unity_spine_textures, unity_tmp_shaders,
                                 unity_trimmed_sprites)
from grea.recovery.unity.unity_repair_files import Changes, bundle_files

SAMPLES = 10


def _clip_paths(project):
    files, guids = unity_clip_paths.project_files(project)
    texts, clips = unity_clip_paths.animated_clips(files)
    users, _ = unity_clip_paths.animation_users(project, files, guids, clips)
    reached = {}
    for _, _, tree, used in users:
        present = tree.codes().keys()
        for clip in used:
            reached.setdefault(clip, set()).update(present)
    rows = []
    for clip, codes in reached.items():
        if lost := (clips[clip] - codes) | unity_clip_paths.unnamed_codes(texts[clip]):
            rows.append((clip.relative_to(project).as_posix(), len(lost)))
    unused = [p for p in clips if p not in reached and unity_clip_paths.unnamed_codes(texts[p])]
    return sorted(rows), dict(paths=sum(n for _, n in rows), unresolvedNamesWithoutUser=len(unused)), len(clips)


def _material_curves(project):
    rows, clips = [], sorted((project / "Assets").rglob("*.anim"))
    for path in clips:
        if found := unity_merged_curves.MERGED.findall(path.read_text(encoding="utf-8", errors="replace")):
            rows.append((path.relative_to(project).as_posix(), len(found)))
    return rows, dict(curves=sum(n for _, n in rows)), len(clips)


def _files(project, suffixes):
    return sum(1 for path in (project / "Assets").rglob("*") if path.suffix in suffixes and path.is_file())


def _missing_references(project):
    marker = unity_missing_references.PLACEHOLDER.encode()
    rows = [(path.relative_to(project).as_posix(), raw.count(marker))
            for path, raw in unity_missing_references.placeholder_users(project).items()]
    return rows, dict(references=sum(n for _, n in rows)), _files(project, unity_missing_references.USERS)


def _records(receipt, examined):
    return [(row["path"], 1) for row in receipt["records"]], {}, examined


def _yaml_files(root):
    count = 0
    for path in root.rglob("*"):
        if path.suffix != ".meta" and not path.is_symlink() and path.is_file():
            with path.open("rb") as stream:
                count += stream.read(5) == b"%YAML"
    return count


def _field_defaults(project, versions):
    totals, rows = Counter(), []
    for path, _, _, counts in unity_field_defaults.changes(project / "Assets", unity_field_defaults.rules(versions)):
        totals.update(counts)
        rows.append((path.relative_to(project).as_posix(), sum(counts.values())))
    return rows, dict(fields=dict(sorted(totals.items())))


def check(project, versions=(), directories=(), jobs=4, python=None):
    """{check: row}. A row is clean, found or not_checked, and names the command that repairs what it found.

    ``examined`` counts what a check read: AnimationClips, Shaders, Spine pages and so on. A check that read none of
    its kind is not_checked with the reason, because a project without animations proves nothing about them."""
    planned, result = Changes(project, write=False), {}

    def add(name, command, rows, detail, examined, what="files"):
        if not rows and not examined:
            return skip(name, f"no {what} in Assets/", NO_CONTENT)
        result[name] = dict(status="found" if rows else "clean", files=len(rows), examined=examined, **detail,
                            samples=[path for path, _ in sorted(rows, key=lambda r: (-r[1], r[0]))[:SAMPLES]],
                            **({"repair": command} if rows else {}))

    def skip(name, reason, cause=NEEDS_INPUT):
        result[name] = dict(status="not_checked", cause=cause, reason=reason)

    add("clipPaths", "asset rebind-animation-paths", *_clip_paths(project), "AnimationClip with bound paths")
    add("materialCurves", "asset restore-material-curves", *_material_curves(project), "AnimationClip")
    add("missingReferences", "asset rebind-missing-references", *_missing_references(project),
        "Prefab, scene, asset, Material, controller or Playable")
    add("shaderVariants", "asset keep-shader-variants",
        *_records(unity_shader_variants.declare_runtime_variants(planned), _files(project, (".shader",))), "Shader")
    spine = unity_spine_textures.keep_border_pixels(planned)
    add("spineTextures", "asset keep-spine-border-pixels", *_records(spine, spine["counts"]["pages"]), "Spine atlas page")
    if package := unity_tmp_shaders.find_package(project):
        tmp = unity_tmp_shaders.replace(planned, package)
        add("tmpShaders", "asset use-package-tmp-shaders", *_records(tmp, tmp["shaders"]), "TextMesh Pro Shader")
    else:
        skip("tmpShaders", "com.unity.ugui 2.x is not resolved in this project")
    layout = unity_layout_limits.examine(project)
    if layout["applies"]:
        # A project that already turns the limit off has nothing left to check.
        examined = 1 if layout["handledBy"] else _files(project, (".prefab", ".unity"))
        add("layoutLimits", "asset keep-layout-sizes", list(layout["objects"].items()),
            dict(objects=sum(layout["objects"].values()), handledBy=layout["handledBy"], authored=len(layout["authored"])),
            examined, "Prefab or scene")
    elif layout["version"]:
        # Only ugui 2.6 cuts the size of a group without visible children; other versions have nothing to repair.
        skip("layoutLimits", f"com.unity.ugui {layout['version']} has no such limit; only 2.6 has", NO_CONTENT)
    else:
        skip("layoutLimits", "com.unity.ugui is not resolved in this project")
    unknown = [version for version in versions if not unity_field_defaults.version_key(version)]
    if not versions:
        skip("fieldDefaults", "pass --source-version")
    elif unknown:
        skip("fieldDefaults", "unknown --source-version: " + ", ".join(unknown))
    elif not unity_field_defaults.rules(versions):
        skip("fieldDefaults", "no field in the table is newer than the source version", NO_CONTENT)
    else:
        add("fieldDefaults", "asset plan-unity-field-defaults", *_field_defaults(project, versions),
            _yaml_files(project / "Assets"), "serialized YAML file")
    if directories:
        receipt = unity_trimmed_sprites.repair(planned, bundle_files(directories), jobs, True, python)
        lost, rows = receipt["unreadableBundles"], _records(receipt, receipt["sourceSprites"])[0]
        # Clean needs source Sprites to compare with: unread bundles and files that are no bundles prove nothing.
        if rows or receipt["sourceSprites"] and not lost:
            add("trimmedSprites", "asset repair-trimmed-sprites", rows,
                dict(sourceSprites=receipt["sourceSprites"], unreadableBundles=len(lost)), receipt["sourceSprites"])
        elif lost:
            skip("trimmedSprites", f"{len(lost)} of {receipt['bundles']} source bundles could not be read: {lost[0]['error']}")
        else:
            skip("trimmedSprites", f"no packed Sprite in the {receipt['bundles']} files of --bundles")
    else:
        skip("trimmedSprites", "pass --bundles")
    return result
