"""Prefab development command declarations and orchestration.

Algorithms and transaction guards remain in grea.development.
"""

from grea.kernel.errors import fail

from grea.contracts.command import StageActions, command_help

actions = StageActions("development")


@actions.declare("intake")
def _intake_parameters(sub, *, include_intake_plan):
    intake = sub.add_parser("intake").add_subparsers(dest="action", required=True)
    requirements = intake.add_parser("package-requirements")
    for option in ("candidate", "target", "source-project", "editor-path", "evidence", "expected-evidence", "out"):
        requirements.add_argument("--" + option, required=True)
    binding_plan = intake.add_parser("bindings-plan")
    for option in ("source", "target", "out"):
        binding_plan.add_argument("--" + option, required=True)
    binding_mode = binding_plan.add_mutually_exclusive_group(required=True)
    binding_mode.add_argument("--spec")
    binding_mode.add_argument("--complete-from")
    binding_plan.add_argument("--expected-candidate")
    binding_plan.add_argument("--dependency-report")
    binding_prepare = intake.add_parser("prepare-bindings")
    for option in ("plan", "expected-plan", "out", "editor-path"):
        binding_prepare.add_argument("--" + option, required=True)
    binding_prepare.add_argument("--timeout", type=int, default=600)
    binding_export = intake.add_parser("export-bindings")
    for option in ("preparation", "expected-plan", "native-runtime", "expected-native-producer", "out"):
        binding_export.add_argument("--" + option, required=True)
    binding_spec = intake.add_parser("spec-bindings")
    for option in ("candidate", "target", "expected-manifest", "mapping", "out"):
        binding_spec.add_argument("--" + option, required=True)
    binding_spec.add_argument("--policy")
    binding_spec.add_argument("--preparation-receipt")
    binding_spec.add_argument("--reuse-exact-assets", action="store_true")
    binding_spec.add_argument("--asset-evidence", action="append", default=[])
    binding_spec.add_argument("--expected-asset-evidence", action="append", default=[])
    binding_spec.add_argument("--binding-source")
    binding_spec.add_argument("--dependency-report")
    binding_spec.add_argument("--classify", action="store_true")
    binding_spec.add_argument("--script-target-root")
    binding_spec.add_argument("--runtime-readback")
    for option in ("source-project", "dotnet", "sdk-root"):
        binding_spec.add_argument("--" + option)
    if include_intake_plan:
        from grea.features.prefab.commands import intake_plan_parameters

        intake_plan_parameters(intake.add_parser("plan"))
    binding_spec.add_argument("--package-evidence")
    binding_spec.add_argument("--expected-package-evidence")
    intake_apply = intake.add_parser("apply", description="Apply a reviewed additive intake plan to the existing Unity project.")
    intake_apply.add_argument("--plan", required=True, help="Reviewed plan JSON and sibling identity from prefab intake-plan")
    intake_apply.add_argument("--expected-plan", required=True, help="Exact SHA-256 of the reviewed intake plan")
    intake_apply.add_argument("--out", required=True, help="Fresh directory for the transaction journal and native readback")
    intake_apply.add_argument("--editor-path", required=True, help="Installed Unity Editor executable matching the target project")
    intake_apply.add_argument("--timeout", type=int, default=600, help="Native operation budget in seconds")
    command_help(intake_apply, effects=("Writes target project and transaction files and launches Unity for native import and readback.",),
                 next_steps=("Check the native receipt and journal before continuing development or choosing intake-rollback.",))
    intake_rollback = intake.add_parser("rollback", description="Roll back the owned changes in a recorded additive intake transaction.")
    intake_rollback.add_argument("--transaction", required=True, help="Existing intake-apply transaction directory containing the journal")
    intake_rollback.add_argument("--expected-plan", required=True, help="Exact SHA-256 of the plan bound to the transaction")
    intake_rollback.add_argument("--editor-path", required=True, help="Installed Unity Editor executable for native rollback verification")
    intake_rollback.add_argument("--timeout", type=int, default=600, help="Native rollback budget in seconds")
    command_help(intake_rollback, effects=("May restore target project files, update the transaction and launch Unity.",))


@actions.handle("intake")
def _intake(a):
    if a.action == "package-requirements":
        from grea.development.intake_package_requirements import preview

        return preview(
            a.candidate, a.target, a.source_project, a.editor_path, a.evidence, a.expected_evidence, a.out
        )
    if a.action == "spec-bindings":
        from grea.development.intake_binding_spec import generate

        classification = None
        if a.classify:
            if not all((a.source_project, a.dotnet, a.sdk_root)):
                fail(
                    "INTAKE_DEPENDENCY_CONTEXT",
                    "--classify",
                    "Explicit source project, dotnet and SDK root required",
                )
            classification = dict(
                sourceProject=a.source_project,
                dotnet=a.dotnet,
                sdkRoot=a.sdk_root,
                scriptTargetRoot=a.script_target_root,
                runtimeReadback=a.runtime_readback,
            )
        if len(a.asset_evidence) != len(a.expected_asset_evidence):
            fail(
                "INTAKE_ASSET_EVIDENCE",
                "--asset-evidence",
                "Every explicit asset evidence file requires its exact SHA-256",
            )
        asset_evidence = [dict(path=p, sha256=h) for p, h in zip(a.asset_evidence, a.expected_asset_evidence)]
        return generate(
            a.candidate,
            a.target,
            a.expected_manifest,
            a.mapping,
            a.out,
            a.policy,
            a.preparation_receipt,
            a.package_evidence,
            a.expected_package_evidence,
            classification,
            reuse_exact_assets=a.reuse_exact_assets,
            asset_evidence=asset_evidence,
            binding_source=a.binding_source,
            dependency_report=a.dependency_report,
        )
    if a.action == "export-bindings":
        from grea.development.intake_bindings import export_existing

        return export_existing(a.preparation, a.expected_plan, a.native_runtime, a.expected_native_producer, a.out)
    if a.action == "bindings-plan":
        if a.complete_from:
            from grea.kernel.candidate_snapshot import snapshot, verify

            incoming, _, files, manifest_sha = snapshot(a.complete_from)
            verify(incoming, files)
            if manifest_sha != a.expected_candidate:
                fail(
                    "INTAKE_CANDIDATE_DRIFT",
                    a.complete_from,
                    "Exact reviewed candidate manifest required for completion",
                )
            from grea.development.intake_binding_completion import propose

            return propose(incoming, a.target, a.source, a.out, dependency_report=a.dependency_report)
        from grea.development.intake_bindings import preview

        return preview(a.source, a.target, a.spec, a.out)
    if a.action == "prepare-bindings":
        from grea.development.intake_bindings import execute

        return execute(a.plan, a.expected_plan, a.out, a.editor_path, a.timeout)
    if a.action == "plan":
        from grea.development.intake import plan_from_args

        return plan_from_args(a)
    from grea.development.intake_native import execute, recover

    if a.action == "apply":
        return execute(a.plan, a.out, a.editor_path, a.expected_plan, a.timeout)
    return recover(a.transaction, a.editor_path, a.expected_plan, a.timeout)


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


