"""Build development command declarations and orchestration.

Algorithms and transaction guards remain in grea.development.
"""

from grea.development.reporting import p0_report, publish_inspection

from grea.contracts.command import StageActions, command_help

actions = StageActions("development")


@actions.declare("payload")
def _payload_parameters(sub):
    payload = sub.add_parser("payload").add_subparsers(dest="action", required=True)
    payload_verify = payload.add_parser("verify", description="Read and verify payload files against a frozen manifest.")
    payload_verify.add_argument("--root", required=True, help="Existing root containing the payload files")
    payload_verify.add_argument("--manifest", required=True, help="Payload manifest with relative file paths, byte counts and SHA-256")
    payload_verify.add_argument("--scope", help="Limit verification to a manifest-relative subtree")
    payload_verify.add_argument("--allow-unlisted", action="store_true", help="Allow extra files outside the manifest's declared set")
    payload_verify.add_argument("--unity-artifact", action="store_true", help="Verify a Unity Player artifact using the artifact manifest contract")
    payload_plan = payload.add_parser("plan", description="Plan independent copies of a verified generic payload, with optional declared overrides.")
    payload_plan.add_argument("--root", required=True, help="Existing root containing the frozen baseline payload")
    payload_plan.add_argument("--manifest", required=True, help="Baseline payload manifest with exact file identities")
    payload_plan.add_argument("--target", required=True, help="Fresh promotion destination under an existing parent, disjoint from source and override inputs")
    payload_plan.add_argument("--out", required=True, help="Separate fresh directory for payload-plan.json and plan-identity.json")
    payload_plan.add_argument("--overrides", help="Optional version-1 replacement manifest. Requires --override-root")
    payload_plan.add_argument("--override-root", help="Root containing replacement bytes named by --overrides")
    command_help(payload_plan, effects=("Reads payload bytes and writes only the plan directory.",),
                 next_steps=("Review payload-plan.json and use planSha256 with grea build payload-apply.",))
    payload_apply = payload.add_parser("apply", description="Materialize and verify the reviewed payload in its fresh destination.")
    payload_apply.add_argument("--plan", required=True, help="payload-plan.json with sibling plan-identity.json from payload-plan")
    payload_apply.add_argument("--expected-plan", required=True, help="Exact planSha256 from the reviewed payload-plan receipt")
    payload_apply.add_argument("--out", required=True, help="Fresh transaction directory for the journal and verification receipts")
    command_help(payload_apply, conditions=("The pinned source and overrides must still match. The planned destination must remain absent.",),
                 effects=("Writes the transaction directory and promotes verified copies to the planned destination without replacing an existing payload.",),
                 next_steps=("Use grea build payload-verify with the promoted destination and emitted payload-manifest.json.",))


@actions.handle("payload")
def _payload(a):
    from grea.development.payload import verify_manifest, plan, apply

    if a.action == "verify":
        return verify_manifest(
            a.root, a.manifest, a.scope, allow_unlisted=a.allow_unlisted, artifact=a.unity_artifact
        )
    if a.action == "plan":
        return plan(a.root, a.manifest, a.target, a.out, a.overrides, a.override_root)
    return apply(a.plan, a.out, a.expected_plan)


@actions.declare("build-filter", route="filter")
def _build_filter_parameters(sub):
    bf = sub.add_parser("build-filter").add_subparsers(dest="action", required=True)
    bc = bf.add_parser("collect")
    for f in ("project", "spec", "out", "editor-path"):
        bc.add_argument("--" + f, required=True)
    bc.add_argument("--timeout", type=int, default=600)
    bc.add_argument("--summary", action="store_true")
    bp = bf.add_parser("plan")
    for f in ("project", "snapshot", "sources", "target", "out"):
        bp.add_argument("--" + f, required=True)
    bp.add_argument("--summary", action="store_true")


@actions.handle("build-filter")
def _build_filter(a):
    from grea.kernel.io import read, load

    if a.action == "collect":
        from grea.development.build_filter import collect

        return collect(a.project, a.spec, a.out, a.editor_path, a.timeout)
    from grea.development.build_filter import plan

    inputs = [a.project, a.snapshot, a.sources, a.target]
    data = plan(a.project, load(read(a.target)), p0_report(a.snapshot), load(read(a.sources)))
    name = "build-filter-plan.json"
    return publish_inspection(a, data, inputs, name)


def _editor(a):
    if a.editor_path:
        return a.editor_path
    from grea.providers import unity_editor

    return unity_editor()


@actions.declare("player-copy", "player-build", "player-package", "player-smoke")
def _player_parameters(sub):
    copy = sub.add_parser("player-copy", description="Copy a Unity project for a test build, add the viewport runtime and open the copy once.")
    copy.add_argument("--project", required=True, help="Unity project; it is only read")
    copy.add_argument("--out", required=True, help="New directory outside the project for the copy and the receipt")
    copy.add_argument("--editor-path", help="Override the managed Unity Editor")
    copy.add_argument("--timeout", type=int, default=10800, help="Seconds for the first open, 60..10800")
    command_help(copy, effects=("Writes the output directory and starts Unity for the copy. The project itself is not changed.",),
                 next_steps=("Build the copy with grea build player-build.",))
    built = sub.add_parser("player-build", description="Build a macOS Player from a project copy made by player-copy.")
    built.add_argument("--copy", required=True, help="Output directory of player-copy")
    built.add_argument("--out", required=True, help="New directory for the build attempts and their logs")
    built.add_argument("--scene", required=True, action="append", help="Scene path below Assets; repeatable, the first one starts")
    built.add_argument("--prepare-method", action="append", default=[], metavar="CLASS.METHOD",
                       help="Static Editor method of the project to run in the copy before the build, for example to pack content; repeatable")
    built.add_argument("--define", action="append", default=[], metavar="SYMBOL",
                       help="Scripting symbol for this build only, for example the one that enables the project's test assembly; repeatable")
    built.add_argument("--product-name", help="File name of the app; default: the product name of the project")
    built.add_argument("--editor-path", help="Override the managed Unity Editor")
    built.add_argument("--timeout", type=int, default=7200, help="Seconds for one build attempt, 60..7200")
    command_help(built, effects=("Starts Unity. When the build itself completes project settings in the copy, it is built again, at most three times.",),
                 next_steps=("Make a background Player from the manifest with grea build player-package.",))
    package = sub.add_parser("player-package", description="Make a background test Player with an emulated screen from a built macOS Player.")
    package.add_argument("--manifest", required=True, help="artifact-manifest.json of the build")
    package.add_argument("--expected-manifest", required=True, help="Its SHA-256 from the build receipt")
    package.add_argument("--out", required=True, help="New directory for the Player and its own manifest")
    package.add_argument("--viewport", default="750x1334", help="Emulated WIDTHxHEIGHT")
    command_help(package, effects=("Copies, changes and signs the copy for this computer. The build is not changed.",),
                 next_steps=("Check that it starts with grea build player-smoke.",
                             "Use the Player with grea qa player-run and grea qa progression-suite."))
    smoke = sub.add_parser("player-smoke", description="Start a background test Player, photograph it and count exceptions. Needs no project code.")
    smoke.add_argument("--manifest", required=True, help="artifact-manifest.json from player-package")
    smoke.add_argument("--expected-manifest", required=True, help="Its SHA-256 from the package receipt")
    smoke.add_argument("--out", required=True, help="New directory for the log, the pictures and the empty user folder of the Player")
    smoke.add_argument("--viewport", default="750x1334", help="Emulated WIDTHxHEIGHT")
    smoke.add_argument("--duration", type=int, default=30, help="Seconds to let the Player run, 5..600")
    command_help(smoke, effects=("Starts the Player in the background and ends it. Existing saves are not used.",),
                 next_steps=("Look at screen.jpg; gameplay needs a test suite.",))


@actions.handle("player-copy", "player-build", "player-package", "player-smoke")
def _player(a):
    from grea.development import build_player

    if a.command == "player-copy":
        return build_player.copy_project(a.project, a.out, _editor(a), a.timeout)
    if a.command == "player-build":
        return build_player.build(a.copy, a.out, _editor(a), a.scene, a.product_name, a.timeout, a.prepare_method, a.define)
    if a.command == "player-package":
        return build_player.package(a.manifest, a.expected_manifest, a.out, a.viewport)
    return build_player.smoke(a.manifest, a.expected_manifest, a.out, a.viewport, a.duration)


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


