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


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


