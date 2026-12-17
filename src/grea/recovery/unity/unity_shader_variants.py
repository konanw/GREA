"""Declare keywords that code switches at run time so a build keeps their variants.

Unity strips a `shader_feature` variant that no material in the build enables. A keyword that only code enables, such as
the RectMask2D keyword UNITY_UI_CLIP_RECT, must be a `multi_compile` axis or its variants are gone and enabling it has
no effect. The variants of the source build tell the two apart: a `multi_compile` keyword was compiled both on and off
for every combination of the other keywords. Declaring such a keyword as an axis adds no combination that the source
lacks."""
import re

PROGRAM = re.compile(r"^HLSLPROGRAM$.*?^ENDHLSL$", re.M | re.S)
FEATURE = re.compile(r"^#pragma shader_feature_local __ (\w+)$", re.M)
BRANCH = re.compile(r"^#(?:if|elif) (.*)$", re.M)
DEFINED = re.compile(r"(?<!!)defined\((\w+)\)")
# The renderer sets these as global keywords. A local declaration never receives them, so more variants gain nothing.
ENGINE = frozenset("LIGHTPROBE_SH SHADOWS_SCREEN SHADOWS_DEPTH SHADOWS_CUBE SHADOWS_SHADOWMASK SHADOWS_SOFT VERTEXLIGHT_ON "
                   "LIGHTMAP_ON DIRLIGHTMAP_COMBINED DYNAMICLIGHTMAP_ON UNITY_HDR_ON FOG_LINEAR FOG_EXP FOG_EXP2 "
                   "INSTANCING_ON STEREO_INSTANCING_ON".split())


def runtime_keywords(keywords, variants):
    """Keywords compiled on and off for every combination of the others."""
    rows = {frozenset(v) for v in variants}
    return [k for k in keywords if k not in ENGINE and any(k in r for r in rows)
            and {r - {k} for r in rows if k in r} == {r for r in rows if k not in r}]


def keep_runtime_variants(text):
    """(text, keywords) of exported ShaderLab whose programs list their variants as `#if`/`#elif` branches."""
    changed = []

    def program(match):
        body = match[0]
        features = FEATURE.findall(body)
        axes = set(runtime_keywords(features, (DEFINED.findall(line) for line in BRANCH.findall(body) if "defined(" in line)))
        changed.extend(k for k in features if k in axes)
        return FEATURE.sub(lambda m: f"#pragma multi_compile_local __ {m[1]}" if m[1] in axes else m[0], body)

    return PROGRAM.sub(program, text), changed


def declare_runtime_variants(changes):
    """Apply the rule to the Shaders of an already exported project."""
    records = []
    for path in sorted((changes.project / "Assets").rglob("*.shader")):
        raw = path.read_bytes()
        try:
            new, keywords = keep_runtime_variants(raw.decode("utf-8"))
        except UnicodeDecodeError:
            continue  # exported programs are UTF-8
        if keywords:
            records.append(dict(changes.replace(path, raw, new.encode()), keywords=sorted(set(keywords))))
    return dict(counts=dict(shaders=len(records)), records=records)
