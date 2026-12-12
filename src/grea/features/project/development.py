"""Project development command declarations and orchestration.

Algorithms and transaction guards remain in grea.development.
"""

from pathlib import Path
from grea.development.reporting import p0_report, publish_inspection

from grea.contracts.command import StageActions, command_help

actions = StageActions("development")


@actions.declare("stage-reference-repairs")
def _reference_repairs_parameters(sub):
    parser = sub.add_parser("stage-reference-repairs", help="Stage reviewed Unity YAML reference repairs without editing the project")
    parser.add_argument("--project", required=True, help="Existing Unity project")
    parser.add_argument("--spec", required=True, help="Reviewed unity-reference-repair-request JSON")
    parser.add_argument("--out", required=True, help="Fresh delta directory containing apply.json")


@actions.handle("stage-reference-repairs")
def _reference_repairs(args):
    from grea.development.unity_reference_repairs import stage_request

    return stage_request(args.project, args.spec, args.out)


@actions.declare("project", route="")
def _project_parameters(sub):
    project = sub.add_parser("project").add_subparsers(dest="action", required=True)
    inspect = project.add_parser("inspect", description="Inspect an existing project and its local development context without launching an Editor.")
    inspect.add_argument("--project", required=True, help="Root directory of the existing project to inspect")
    inspect.add_argument("--assets", action="store_true", help="Include the local asset inventory in the result")


@actions.handle("project")
def _project(a):
    from grea.development.context import inspect

    return inspect(a.project, a.assets)


@actions.declare("adopt")
def _adopt_parameters(sub):
    adopt = sub.add_parser("adopt").add_subparsers(dest="action", required=True)
    plan = adopt.add_parser("plan", description="Plan candidate adoption by comparing the frozen baseline, current project and incoming generation.")
    plan.add_argument("--candidate", required=True, help="Frozen candidate project root with its owning manifest")
    plan.add_argument("--baseline", help="Frozen export independent of the target, with the same namespace and target profile as the candidate. Required on first adoption")
    plan.add_argument("--sdk-migration", help="Reviewed managed SDK migration JSON bound to this candidate and target inventory")
    plan.add_argument("--expected-sdk-migration", help="Exact SHA-256 of --sdk-migration. Supply both flags together")
    plan.add_argument("--target", required=True, help="Existing project root that will receive the candidate after approval")
    plan.add_argument("--lineage", help="Stable project namespace for a legacy recovery manifest without a declared namespace")
    plan.add_argument("--out", required=True, help="Fresh directory for adoption-plan.json, plan-identity.json and adoption-result.json")
    command_help(
        plan,
        conditions=(
            "First adoption into a target without saved adoption state requires --baseline (ADOPT_BASELINE_REQUIRED).",
            "For a later adoption, saved state supplies the baseline. If supplied explicitly, --baseline must match the last adopted manifest digest.",
            "--target must be independent of --candidate and --baseline. Supply --sdk-migration and --expected-sdk-migration together for a reviewed SDK change.",
        ),
        inputs=("An incoming candidate and its owning manifest, an existing target, and either a frozen baseline export or matching saved adoption state.",),
        effects=("Writes only the plan, identity and result in --out. Target and source projects are read only.",),
        next_steps=(
            "Use grea project inspect --project TARGET for a read-only target check. Review conflicts and planSha256 before passing the plan to grea project adopt-apply.",
        ),
    )
    apply = adopt.add_parser("apply", description="Apply an approved adoption plan and verify the changed assets in Unity.")
    apply.add_argument("--plan", required=True, help="adoption-plan.json with its sibling plan-identity.json from adopt-plan")
    apply.add_argument("--expected-plan", required=True, help="Exact planSha256 from the reviewed adopt-plan receipt")
    apply.add_argument("--out", required=True, help="Fresh transaction directory for backups, journal and native evidence")
    apply.add_argument("--editor-path", required=True, help="Installed Unity Editor executable matching the target project")
    apply.add_argument("--timeout", type=int, default=600, help="Native operation budget in seconds")
    command_help(
        apply,
        conditions=("Use an approved conflict-free Unity plan with unchanged candidate bytes and target state. Creator adoption supports preview only.",),
        inputs=("adoption-plan.json and plan-identity.json produced by grea project adopt-plan.",),
        effects=("Writes the target project and transaction directory, and launches Unity to apply, save and independently reopen.",),
        next_steps=("Use the transaction journal to choose adopt-finalize or adopt-rollback if execution stops before completion.",),
    )
    recover = adopt.add_parser("rollback", description="Restore the before-images of an interrupted adoption transaction.")
    recover.add_argument("--transaction", required=True, help="Existing adoption transaction directory containing journal.json and backups")
    recover.add_argument("--editor-path", required=True, help="Installed Unity Editor executable for native restoration")
    recover.add_argument("--timeout", type=int, default=600, help="Native operation budget in seconds")
    command_help(recover, effects=("May write the target project and transaction journal and launch Unity.",))
    finalize = adopt.add_parser("finalize", description="Complete a pending adoption after native readback of the applied assets.")
    finalize.add_argument("--transaction", required=True, help="Existing adoption transaction directory with pending journal and native receipts")
    finalize.add_argument("--editor-path", required=True, help="Installed Unity Editor executable for independent readback")
    finalize.add_argument("--timeout", type=int, default=600, help="Native operation budget in seconds")
    finalize.add_argument("--canonicalize-parent-case", action="store_true", help="Allow the transaction to reconcile parent directory spelling before final verification")
    command_help(finalize, effects=("May update the target and transaction state and launch Unity for verification.",))


@actions.handle("adopt")
def _adopt(a):
    if a.action == "plan":
        from grea.development.adoption import preview

        return preview(
            a.candidate, a.target, a.out, a.baseline, a.lineage, a.sdk_migration, a.expected_sdk_migration
        )
    if a.action == "apply":
        from grea.development.adoption_native import execute

        return execute(a.plan, a.out, a.editor_path, a.timeout, a.expected_plan)
    if a.action == "finalize":
        from grea.development.adoption_native import finalize

        return finalize(a.transaction, a.editor_path, a.timeout, a.canonicalize_parent_case)
    from grea.development.adoption_native import recover

    return recover(a.transaction, a.editor_path, a.timeout)


@actions.declare("unity")
def _unity_parameters(sub):
    unity = sub.add_parser("unity").add_subparsers(dest="action", required=True)
    unity_plan = unity.add_parser("plan", description="Plan exact Unity project operations and capture their input identities.")
    unity_plan.add_argument("--project", required=True, help="Existing Unity project root to inspect")
    unity_plan.add_argument("--spec", required=True, help="Reviewed Unity operation specification JSON")
    unity_plan.add_argument("--out", required=True, help="Fresh directory for unity-plan.json and its identity")
    command_help(unity_plan, effects=("Writes the plan to --out without editing the project or starting Unity.",),
                 next_steps=("Review the write set and use its planSha256 with grea project unity-apply.",))
    unity_apply = unity.add_parser("apply", description="Apply a hash-pinned Unity operation plan.")
    unity_apply.add_argument("--plan", required=True, help="unity-plan.json and its sibling plan-identity.json from unity-plan")
    unity_apply.add_argument("--expected-plan", required=True, help="Exact planSha256 of the reviewed operation plan")
    unity_apply.add_argument("--out", required=True, help="Fresh transaction directory for the journal, backups and readback evidence")
    unity_apply.add_argument("--editor-path", help="Override the managed Unity Editor")
    unity_apply.add_argument("--timeout", type=int, default=600, help="Native operation budget in seconds")
    command_help(unity_apply, effects=("Writes project and transaction files and launches Unity for native operations.",))
    unity_recover = unity.add_parser("recover", description="Recover an interrupted transaction from unity-apply.")
    unity_recover.add_argument("--editor-path", help="Override the managed Unity Editor")
    unity_recover.add_argument("--transaction", required=True, help="Existing transaction directory containing the plan, journal and backups")
    unity_recover.add_argument("--expected-plan", required=True, help="Exact SHA-256 of the transaction's original operation plan")
    unity_recover.add_argument("--timeout", type=int, default=600, help="Native recovery budget in seconds")
    command_help(unity_recover, effects=("May restore project files, update the existing journal and launch Unity.",))
    inspect_move = unity.add_parser("inspect-move", help="Compare a Unity asset move transaction with the current project")
    inspect_move.add_argument("--transaction", required=True, help="Existing unity-apply asset move transaction directory")
    inspect_move.add_argument("--expected-plan", required=True, help="Exact SHA-256 of its original operation plan")
    font_recover = unity.add_parser("recover-font-source", description="Recover font source files from a reviewed post-exit Unity transaction.")
    font_recover.add_argument("--transaction", required=True, help="Existing Unity transaction containing the font work and native receipts")
    font_recover.add_argument("--expected-plan", required=True, help="Exact SHA-256 of that transaction's plan")
    font_recover.add_argument("--review", required=True, help="Reviewed font recovery request JSON bound to the transaction")
    font_recover.add_argument("--out", required=True, help="Fresh directory for recovery backups and receipts")
    for entry in (unity_plan, unity_apply, unity_recover):
        entry.add_argument("--summary", action="store_true")


@actions.handle("unity")
def _unity(a):
    if a.action == "inspect-move":
        from grea.development.unity_move_inspection import inspect_move

        return inspect_move(a.transaction, a.expected_plan)
    if a.action == "recover-font-source":
        from grea.development.build_font_recovery import recover_reviewed

        return recover_reviewed(a.transaction, a.expected_plan, a.review, a.out)
    from grea.development.unity import plan, apply, recover

    if a.action in ("apply", "recover") and not a.editor_path:
        from grea.providers import unity_editor
        a.editor_path = unity_editor()
    if a.action == "recover":
        return recover(a.transaction, a.editor_path, a.expected_plan, a.timeout)
    return (
        plan(a.project, a.spec, a.out)
        if a.action == "plan"
        else apply(a.plan, a.out, a.editor_path, a.expected_plan, a.timeout)
    )


@actions.declare("batch")
def _batch_parameters(sub):
    batch = sub.add_parser("batch").add_subparsers(dest="action", required=True)
    bp = batch.add_parser("plan", description="Plan a bounded Unity asset batch and capture its dependencies and write set.")
    bp.add_argument("--project", required=True, help="Existing Unity project root to inspect")
    bp.add_argument("--spec", required=True, help="Unity batch specification JSON with target asset operations")
    bp.add_argument("--out", required=True, help="Fresh directory for batch-plan.json and plan-identity.json")
    command_help(bp, effects=("Writes only the plan directory.",),
                 next_steps=("Review the write set and use its planSha256 with grea project batch-apply.",))
    ba = batch.add_parser("apply", description="Apply a reviewed Unity asset batch and capture native verification.")
    ba.add_argument("--plan", required=True, help="batch-plan.json with its sibling plan-identity.json")
    ba.add_argument("--expected-plan", required=True, help="Exact planSha256 from the reviewed batch-plan receipt")
    ba.add_argument("--out", required=True, help="Fresh transaction directory for the journal, backups and native evidence")
    ba.add_argument("--editor-path", required=True, help="Installed Unity Editor executable matching the target project")
    ba.add_argument("--timeout", type=int, default=600, help="Native operation budget in seconds")
    command_help(ba, effects=("Writes project and transaction files and launches Unity.",))
    br = batch.add_parser("recover", description="Restore an interrupted Unity asset batch from its existing journal.")
    br.add_argument("--transaction", required=True, help="Existing batch-apply transaction with journal.json and backups")
    br.add_argument("--out", required=True, help="Fresh recovery directory for the rollback evidence")
    br.add_argument("--editor-path", required=True, help="Installed Unity Editor executable for native recovery")
    br.add_argument("--timeout", type=int, default=600, help="Native recovery budget in seconds")
    br.add_argument("--expected-journal", help="Expected SHA-256 of the transaction journal, when pinned")
    command_help(br, effects=("May restore project files and launch Unity. Writes recovery evidence to --out.",))


@actions.handle("batch")
def _batch(a):
    from grea.development.batch import plan, apply, recover

    if a.action == "plan":
        return plan(a.project, a.spec, a.out)
    if a.action == "apply":
        return apply(a.plan, a.out, a.editor_path, a.expected_plan, a.timeout)
    return recover(a.transaction, a.out, a.editor_path, a.timeout, a.expected_journal)


@actions.declare("workspace")
def _workspace_parameters(sub):
    workspace = sub.add_parser("workspace").add_subparsers(dest="action", required=True)
    wp = workspace.add_parser("plan", description="Plan a development binding for an existing unbound project.")
    wp.add_argument("--project", required=True, help="Existing project root without a development binding")
    wp.add_argument("--spec", required=True, help="Binding specification JSON with engine and permitted write roots")
    wp.add_argument("--out", required=True, help="Fresh directory for project-plan.json and plan-identity.json")
    command_help(wp, effects=("Writes only the plan directory.",),
                 next_steps=("Review the binding policy and use planSha256 with grea project workspace-apply.",))
    wa = workspace.add_parser("apply", description="Write the workspace binding described by a reviewed setup or rebind plan.")
    wa.add_argument("--plan", required=True, help="project-plan.json with its sibling plan-identity.json")
    wa.add_argument("--expected-plan", required=True, help="Exact planSha256 from the reviewed setup or rebind receipt")
    wa.add_argument("--out", required=True, help="Fresh directory for receipt.json and the previous profile snapshot")
    command_help(wa, effects=("Writes the development profile in the project and evidence in the transaction directory.",),
                 next_steps=("Read back the binding with grea project workspace-inspect --project PROJECT.",))
    wi = workspace.add_parser("inspect", description="Check an existing development binding against the project and active runtime.")
    wi.add_argument("--project", required=True, help="Root of the bound project")
    wi.add_argument("--profile", help="Explicit binding profile path. Defaults to the profile in the project")
    wr = workspace.add_parser("rebind", description="Plan an explicit binding update when the project, policy or implementation identity changes.")
    wr.add_argument("--project", required=True, help="Existing project root to bind to the updated profile")
    wr.add_argument("--profile", required=True, help="Existing development binding profile to review")
    wr.add_argument("--expected-profile", required=True, help="Exact SHA-256 of the existing binding profile")
    wr.add_argument("--out", required=True, help="Fresh directory for the reviewed rebind plan and identity")
    wr.add_argument("--accept-authority-change", action="store_true", help="Allow reviewed engine/package authority file changes while retaining the bound engine version")
    wr.add_argument("--spec", help="Optional replacement policy JSON preserving the bound engine")
    command_help(wr, effects=("Writes the rebind plan in --out. The project update takes place in workspace-apply.",),
                 next_steps=("Review authority and policy changes before running grea project workspace-apply.",))


@actions.handle("workspace")
def _workspace(a):
    from grea.development.project_profile import setup_plan, setup_apply, rebind_plan, inspect

    if a.action == "plan":
        return setup_plan(a.project, a.spec, a.out)
    if a.action == "apply":
        return setup_apply(a.plan, a.expected_plan, a.out)
    if a.action == "inspect":
        return inspect(a.project, a.profile)
    return rebind_plan(a.project, a.profile, a.expected_profile, a.out, a.accept_authority_change, a.spec)


@actions.declare("production")
def _production_parameters(sub):
    production = sub.add_parser("production").add_subparsers(dest="action", required=True)
    pp = production.add_parser("plan")
    pp.add_argument("--project", required=True)
    pp.add_argument("--spec", required=True)
    pp.add_argument("--out", required=True)
    pa = production.add_parser("apply")
    pa.add_argument("--plan", required=True)
    pa.add_argument("--expected-plan", required=True)
    pa.add_argument("--out", required=True)
    pa.add_argument("--editor-path", required=True)
    pa.add_argument("--timeout", type=int, default=600)
    pr = production.add_parser("recover")
    pr.add_argument("--transaction", required=True)
    pr.add_argument("--out", required=True)
    pr.add_argument("--editor-path", required=True)
    pr.add_argument("--timeout", type=int, default=600)
    pr.add_argument("--expected-journal")


@actions.handle("production")
def _production(a):
    from grea.development.production import plan, apply, recover

    if a.action == "plan":
        return plan(a.project, a.spec, a.out)
    if a.action == "apply":
        return apply(a.plan, a.out, a.editor_path, a.expected_plan, a.timeout)
    return recover(a.transaction, a.out, a.editor_path, a.timeout, a.expected_journal)


@actions.declare("structure")
def _structure_parameters(sub):
    structure = sub.add_parser("structure").add_subparsers(dest="action", required=True)
    si = structure.add_parser("inspect")
    si.add_argument("--project", required=True)
    si.add_argument("--snapshot")
    si.add_argument("--exceptions")
    si.add_argument("--out", required=True)
    si.add_argument("--product-root")
    si.add_argument("--profile")
    si.add_argument("--summary", action="store_true")
    sp = structure.add_parser("plan")
    for f in ("audit", "mappings", "out"):
        sp.add_argument("--" + f, required=True)
    sp.add_argument("--snapshot")
    sp.add_argument("--consumer-resolutions")
    sp.add_argument("--summary", action="store_true")


@actions.handle("structure")
def _structure(a):
    from grea.kernel.io import read, load
    from grea.development.structure_audit import inspect, build_plan

    if a.action == "inspect":
        inputs = [a.project] + [x for x in (a.snapshot, a.exceptions) if x]
        data = inspect(
            a.project,
            p0_report(a.snapshot) if a.snapshot else None,
            load(read(a.exceptions)) if a.exceptions else None,
            a.product_root,
            a.profile,
        )
        if data.get("productRoot") and data.get("profileIdentity"):
            inputs.append(str(Path(data["productRoot"]) / data["profileIdentity"]["path"]))
    else:
        inputs = (
            [a.audit, a.mappings]
            + ([a.snapshot] if a.snapshot else [])
            + ([a.consumer_resolutions] if a.consumer_resolutions else [])
        )
        data = build_plan(
            p0_report(a.audit),
            load(read(a.mappings)),
            p0_report(a.snapshot) if a.snapshot else None,
            load(read(a.consumer_resolutions)) if a.consumer_resolutions else None,
        )
    name = "structure-" + a.action + ".json"
    return publish_inspection(a, data, inputs, name)


@actions.declare("native")
def _native_parameters(sub):
    native = sub.add_parser("native").add_subparsers(dest="action", required=True).add_parser("readback")
    for f in ("project", "spec", "out", "editor-path"):
        native.add_argument("--" + f, required=True)
    native.add_argument("--timeout", type=int, default=600)
    native.add_argument("--summary", action="store_true")


@actions.handle("native")
def _native(a):
    from grea.development.native_readback import inspect

    return inspect(a.project, a.spec, a.out, a.editor_path, a.timeout)


@actions.declare("refresh-unity-sources")
def _refresh_sources_parameters(sub):
    refresh = sub.add_parser("refresh-unity-sources").add_subparsers(dest="action", required=True)
    plan = refresh.add_parser("plan", help="Project two sealed replays and preview a member-level Unity source refresh")
    plan.add_argument("--request", required=True, help="Source refresh input manifest")
    plan.add_argument("--expected-request", required=True, help="SHA-256 of the input manifest")
    plan.add_argument("--out", required=True, help="New plan and staged-source directory")
    apply = refresh.add_parser("apply", help="Verify and transactionally install a fixed source refresh plan")
    apply.add_argument("--plan", required=True, help="Path to the fixed plan.json")
    apply.add_argument("--expected-plan", required=True, help="SHA-256 of the reviewed plan")
    apply.add_argument("--out", required=True, help="New transaction and receipt directory")


@actions.handle("refresh-unity-sources")
def _refresh_sources(a):
    if a.action == "plan":
        from grea.features.project.source_refresh import plan

        return plan(a.request, a.expected_request, a.out)
    from grea.development.source_refresh import apply

    return apply(a.plan, a.expected_plan, a.out)


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


