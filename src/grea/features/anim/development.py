"""Anim development command declarations: source animation reference series and frame-by-frame comparison.

Algorithms remain in grea.development (anim_reference, anim_tweens, anim_compare).
"""

from grea.contracts.command import StageActions

actions = StageActions("development")


@actions.declare("anim", route="")
def _anim_parameters(sub):
    anim = sub.add_parser("anim").add_subparsers(dest="action", required=True)
    reference = anim.add_parser("reference", help="Sample source animation data (Cocos Creator 2.x clip, cc.tween/cc.Action timelines) frame by frame")
    reference.add_argument("--out", required=True)
    reference.add_argument("--clip", help="Cocos AnimationClip JSON: the clip object, a serialized instance list or a {instances, root} document")
    reference.add_argument("--manifest", help="Recovery source-manifest.json: clips by --clip-name and sprite frame names")
    reference.add_argument("--clip-name", help="Clip in the manifest: sourceId, uuid, logical path (or its tail) or clip name")
    reference.add_argument("--tweens", help="Tween descriptions: {\"tweens\": [...]}, a list, or an anim extract-tweens result")
    reference.add_argument("--chain", action="append", help="Tween id to sample (repeatable; default all)")
    reference.add_argument("--param", action="append", help="EXPRESSION=VALUE for an unknown tween value, e.g. this.tweenTime=0.3")
    reference.add_argument("--target", action="append", help="TARGET_EXPRESSION=NODE_PATH, e.g. this.node=. (tween target as a reference node)")
    reference.add_argument("--root", default=".", help="Reference path of the clip's Animation node (default .)")
    reference.add_argument("--fps", type=int, default=60)
    reference.add_argument("--duration", type=float, help="Seconds to sample (default: clip length or last tween step)")
    reference.add_argument("--speed", type=float, help="Clip speed override (AnimationState.speed)")
    reference.add_argument("--wrap-mode", help="normal, loop, pingpong, reverse, loopreverse, pingpongreverse or the WrapMode number")
    reference.add_argument("--repeat-count", type=float, help="Clip repeat count (default 1 cycle)")
    reference.add_argument("--clip-start", type=float, default=0.0, help="Seconds after reference time 0 at which the clip starts")
    reference.add_argument("--sprite-names", help="JSON object sprite frame uuid -> name (adds to the manifest's names)")
    tweens = anim.add_parser("extract-tweens", help="Extract cc.tween chains and runAction trees from source JavaScript as tween descriptions")
    tweens.add_argument("--js", action="append", required=True, help="Source JavaScript file (repeatable), e.g. one class per file")
    tweens.add_argument("--context", action="append", help="Extra files read only for class field defaults (base classes)")
    tweens.add_argument("--method", help="Keep only chains inside this method")
    tweens.add_argument("--out", required=True)
    compare = anim.add_parser("compare", help="Compare a reference series with Player node states (capture-sequence track) frame by frame")
    compare.add_argument("--reference", required=True, help="anim-reference.json from anim reference")
    compare.add_argument("--test", required=True, help="capture-sequence folder with state-NNNNN.json, or a JSON {frames: [...]}")
    compare.add_argument("--out", required=True)
    compare.add_argument("--map", help="JSON object (or file) reference node -> Player path; a value 're:<regex>' matches")
    compare.add_argument("--root", help="Player path of the reference root '.' (default: the capture's single track root)")
    compare.add_argument("--align", choices=("motion", "auto", "start"), default="motion",
                         help="motion: first Player motion meets the first reference motion; auto: smallest deviation; start: --test-start")
    compare.add_argument("--test-start", type=int, default=0, help="Player frame index of reference time 0 (align start)")
    compare.add_argument("--search", type=int, default=120, help="Player frames searched for the start (align auto; also reported for motion)")
    compare.add_argument("--clock", choices=("game", "unscaled", "real", "index"), default="game",
                         help="Player elapsed time: Time.time (default), Time.unscaledTime, real time or frame index / fps")
    compare.add_argument("--tolerance", help="position=2,scale=0.02,angle=1,opacity=8,color=8,size=2,fill=0.02,other=0.01 (any subset)")
    compare.add_argument("--position", choices=("local", "anchored", "screen"), default="local")
    compare.add_argument("--position-mode", choices=("relative", "absolute"), default="relative",
                         help="relative removes the constant offset between source and Player positions")
    compare.add_argument("--alpha", choices=("own", "effective"), default="own",
                         help="Opacity from the node's own CanvasGroup/graphic alpha or the effective alpha with parents")
    compare.add_argument("--properties", help="Comma-separated properties or groups to compare (default all)")
    compare.add_argument("--tail", type=float, default=0.0, help="Seconds compared after the reference ends (held values)")
    compare.add_argument("--test-fps", type=float, help="Player fps for --clock index (default: the capture's fps)")
    compare.add_argument("--allow-unmapped", action="store_true",
                         help="Reference nodes without a Player node (e.g. clip paths missing in the source prefab too) do not fail the result")
    compare.add_argument("--no-plots", action="store_true")


@actions.handle("anim")
def _anim(a):
    if a.action == "reference":
        from grea.development.anim_reference import run

        if not (a.clip or a.clip_name or a.tweens):
            raise ValueError("Give --clip, --manifest with --clip-name, or --tweens")
        return run(a.out, a.clip, a.manifest, a.clip_name, a.tweens, a.fps, a.duration, a.speed, a.wrap_mode,
                   a.repeat_count, a.root, a.sprite_names, a.param, a.target, a.chain, a.clip_start)
    if a.action == "extract-tweens":
        from grea.development.anim_tweens import run

        return run(a.js, a.out, a.context, a.method)
    from grea.development.anim_compare import compare

    return compare(a.reference, a.test, a.out, a.map, a.root, a.align, a.test_start, a.search, a.clock, a.tolerance,
                   a.position, a.position_mode, a.alpha, a.properties, a.tail, a.test_fps, not a.no_plots,
                   a.allow_unmapped)


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch
