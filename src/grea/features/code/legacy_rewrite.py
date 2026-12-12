"""Commands of the full-rewrite scheduler: plan, run, status, verify, reset, report and apply."""
import argparse

from grea.contracts.command import Command, command_help, structured
from grea.development.result import development_result


RUN_INPUT = 'Existing rewrite run directory containing plan.json, state.json and the integration snapshot'


def _command(action, parser, description, run):
    return Command('code', action, (), parser, dict(command='code', action=action), description,
                   structured(lambda args: development_result(args, operation=run)))


def plan_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True, help='Root of the Unity project to snapshot. Cocos mode requires the GREA export inventory')
    parser.add_argument('--output', required=True, help='Fresh directory outside the project for plan.json, state.json and the integration snapshot')
    parser.add_argument('--source', choices=('cocos', 'unity'), default='cocos',
                        help='Use the Cocos export inventory (default) or scan restored Unity assemblies')
    parser.add_argument('--source-root', action='append', default=[], help='Unity source folder under Assets (repeatable)')
    parser.add_argument('--define', action='append', default=[], help='Unity source planning and scoped compile symbol (repeatable)')
    compiler = parser.add_mutually_exclusive_group(required=True)
    compiler.add_argument('--unity-editor', help='Unity Editor installation whose engine assemblies the compile gate uses')
    compiler.add_argument('--compile-command', help='Cocos mode only. JSON argv for a compile command printing "Build succeeded."')
    parser.add_argument('--reference', action='append', default=[], help='Extra assembly the runtime scripts compile against')
    grouping = parser.add_mutually_exclusive_group()
    grouping.add_argument('--features', help='JSON {feature: [class or Unity source selector, ...]} pinning groups')
    grouping.add_argument('--spec', help='Unity source JSON with schemaVersion, groups, keep and remove')
    parser.add_argument('--agent', help="'codex' (default) or a JSON agent profile")
    parser.add_argument('--model', help='Agent model (default gpt-6.2-sol, the recommended rewrite model)')
    parser.add_argument('--effort', help='Reasoning effort passed to the agent (default high)')
    parser.add_argument('--jobs', type=int, help='Parallel agents (default 4)')
    parser.add_argument('--timeout-minutes', type=int, help='Wall-clock budget per agent attempt in the generated plan')
    parser.add_argument('--idle-minutes', type=int, help='No-output budget per agent attempt in the generated plan')
    parser.add_argument('--rework-limit', type=int, help='Maximum automatic rework attempts after a failed item gate')
    parser.add_argument('--max-item-lines', type=int, help='Target upper size for splitting planned code items')
    parser.add_argument('--min-item-lines', type=int, help='Target lower size for combining small planned code items')
    parser.add_argument('--common-prefabs', type=int, help='Classes used by at least this many prefabs form the shared layer')
    parser.add_argument('--tween', choices=('keep', 'dotween'), help='dotween only when the project has DOTween installed')
    parser.add_argument('--compile-slots', type=int, help='Compilers that may run at once across all agents (default CPU cores / 4)')
    command_help(
        parser,
        conditions=(
            "Choose one compile gate. With --source unity, use --unity-editor for the built-in assembly gate.",
            "--spec, --source-root and --define require --source unity. --spec and --features are mutually exclusive.",
        ),
        inputs=("A Unity project with the GREA Cocos export inventory (default) or restored Unity source assemblies (--source unity).",),
        effects=(
            "Writes only the new run directory. Invokes Git to create the code snapshot and, in Unity source mode, starts the assembly gate to generate compiler projects. Agents start in rewrite-run.",
        ),
        next_steps=("Review plan.json and use grea code rewrite-status --run RUN before running the first selected item with grea code rewrite-run.",),
    )

    def run(a):
        from grea.development.rewrite import plan, unitysource
        from grea.kernel.errors import fail
        settings = dict(agent=a.agent, model=a.model, effort=a.effort, jobs=a.jobs, timeoutMinutes=a.timeout_minutes,
                        idleMinutes=a.idle_minutes, reworkLimit=a.rework_limit, maxItemLines=a.max_item_lines,
                        minItemLines=a.min_item_lines, commonPrefabs=a.common_prefabs, tween=a.tween,
                        compileSlots=a.compile_slots)
        import json
        if a.source == 'unity':
            if a.compile_command:
                fail('REWRITE_COMPILER', a.project, 'Unity source planning requires the built-in assembly gate')
            return unitysource.create(a.project, a.output, unity_editor=a.unity_editor, references=a.reference,
                                      features=a.features, spec=a.spec, settings=settings, roots=a.source_root,
                                      defines=a.define)
        if a.spec or a.source_root or a.define:
            fail('REWRITE_UNITY_SOURCE_SPEC', a.project, '--spec, --source-root and --define require --source unity')
        command = json.loads(a.compile_command) if a.compile_command else None
        return plan.create(a.project, a.output, unity_editor=a.unity_editor, references=a.reference,
                           features=a.features, settings=settings, compile_command=command)
    return _command('rewrite-plan', parser, 'Plan a full rewrite of a Unity project into ordered agent items on a code-only snapshot.', run)


def round_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--from-run', required=True, help='Earlier Unity rewrite run whose integration commit starts this round')
    parser.add_argument('--spec', required=True, help='JSON spec: phases, shared paths and items with scope, goal and residue')
    parser.add_argument('--output', required=True, help='New run directory')
    parser.add_argument('--agent', help="'codex' (default) or a JSON agent profile")
    parser.add_argument('--model')
    parser.add_argument('--effort')
    parser.add_argument('--jobs', type=int)
    parser.add_argument('--timeout-minutes', type=int)
    parser.add_argument('--idle-minutes', type=int)
    parser.add_argument('--rework-limit', type=int)
    parser.add_argument('--tween', choices=('keep', 'dotween'), help='dotween only when the project has DOTween installed')
    parser.add_argument('--compile-slots', type=int)
    parser.add_argument('--reference', action='append', default=[], help='Extra assembly the code compiles against, e.g. a newly installed DOTween.dll')
    parser.add_argument('--smoke-command', help='JSON list: startup smoke run on the integration after merges; gets '
                        'GREA_SMOKE_REPO and GREA_SMOKE_COMMIT, exits 0 when the game starts')
    parser.add_argument('--smoke-every', type=int, help='Merges per smoke batch (default 8)')
    parser.add_argument('--smoke-timeout-minutes', type=int, help='Smoke time limit (default 30)')

    def run(a):
        import json
        from grea.development.rewrite import unityspec
        settings = dict(agent=a.agent, model=a.model, effort=a.effort, jobs=a.jobs, timeoutMinutes=a.timeout_minutes,
                        idleMinutes=a.idle_minutes, reworkLimit=a.rework_limit, tween=a.tween, compileSlots=a.compile_slots)
        if a.smoke_command:
            settings['smoke'] = dict(command=json.loads(a.smoke_command), every=a.smoke_every or 8,
                                     timeoutMinutes=a.smoke_timeout_minutes or 30)
        return unityspec.create(a.from_run, a.spec, a.output, settings=settings, references=a.reference)
    return _command('rewrite-round', parser, 'Plan a spec-driven rewrite round (waves) on top of an earlier Unity rewrite run.', run)


def run_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True, help=RUN_INPUT)
    parser.add_argument('--jobs', type=int, help='Override the planned number of parallel agents')
    parser.add_argument('--item', action='append', default=[], help='Only these items')
    parser.add_argument('--limit', type=int, help='Start at most this many items, e.g. 1 for the pilot item')
    parser.add_argument('--phase', help='Run only this phase (a wave): foundation, service, core, feature, record, removal, or a spec phase')
    parser.add_argument('--continue-on-failure', action='store_true', help='Start the next phase even if items failed')
    command_help(
        parser,
        effects=("Updates run state, item workspaces and the integration snapshot. Starts configured external agents and compile gates.",),
        next_steps=("Use rewrite-status to review item outcomes and rewrite-apply --dry-run to review the merged commit's project changes.",),
    )

    def run(a):
        from grea.development.rewrite import scheduler
        return scheduler.execute_all(a.run, jobs=a.jobs, only=a.item, limit=a.limit, phase=a.phase,
                                     continue_on_failure=a.continue_on_failure)
    return _command('rewrite-run', parser, 'Run, verify, rework and merge planned rewrite items with parallel external agents; resumable.', run)


def status_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True, help=RUN_INPUT)

    def run(a):
        from grea.development.rewrite import scheduler
        return scheduler.status(a.run)
    return _command('rewrite-status', parser, 'Show item states, running agents and failures of a rewrite run.', run)


def verify_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True, help=RUN_INPUT)
    parser.add_argument('--item', required=True, help='Item ID from rewrite-status whose workspace has been corrected')
    command_help(parser, effects=("Runs external compile checks and can update run state and merge into the run's integration copy.",))

    def run(a):
        from grea.development.rewrite import scheduler
        return scheduler.verify_item(a.run, a.item)
    return _command('rewrite-verify', parser, 'Re-check one item after a manual fix and merge it when every check passes.', run)


def check_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True, help=RUN_INPUT)
    parser.add_argument('--item', required=True, help='Item ID from plan.json that defines the checks and writable scope')
    parser.add_argument('--work', help='Workspace to check (default: the item workspace in the run)')

    def run(a):
        from grea.development.rewrite import scheduler
        result = scheduler.check_item(a.run, a.item, a.work)
        return dict(result, status='ok' if not result['failures'] else 'partial')
    return _command('rewrite-check', parser, "Run one item's checks on a workspace without changing the run state.", run)


def reset_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True, help=RUN_INPUT)
    parser.add_argument('--item', required=True, help='Unmerged item ID from rewrite-status')
    command_help(parser, effects=("Moves the item workspace into the run's archive and updates state to pending.",))

    def run(a):
        from grea.development.rewrite import scheduler
        return scheduler.reset_item(a.run, a.item)
    return _command('rewrite-reset', parser, 'Archive an unmerged item workspace and return the item to pending.', run)


def report_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True, help=RUN_INPUT)
    parser.add_argument('--output', help='Report file (default <run>/report.json)')

    def run(a):
        from grea.development.rewrite import report
        return report.build(a.run, output=a.output)
    return _command('rewrite-report', parser, 'Report time, tokens, quality and a projection measured from a rewrite run.', run)


def apply_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True, help=RUN_INPUT)
    parser.add_argument('--project', required=True, help='Same project root recorded by rewrite-plan')
    parser.add_argument('--dry-run', action='store_true', help='Preview Git changes and managed-reference edits, including their before/after SHA-256 values')
    parser.add_argument('--expect-plan', metavar='SHA256',
                        help='planSha256 from a reviewed --dry-run; the apply is refused when its operations differ from that preview')
    command_help(
        parser,
        conditions=(
            "Apply uses the integration commit selected at invocation and checks touched project files against the last applied commit (or the plan baseline, or the content an earlier apply wrote). Drift blocks the write.",
            "Preview and apply each select a commit. Pass the preview's planSha256 as --expect-plan so an apply whose operations changed since the review is refused.",
        ),
        inputs=("The run's plan.json, state.json and integration Git history, plus the original target project.",),
        effects=(
            "Both modes lock the run directory and the project (one apply per project across runs) and read committed blobs via Git.",
            "--dry-run leaves project bytes and application state intact. It lists Git changes and Unity managed-reference assembly migrations in serializedTypes.edits, including assets outside the Git diff.",
            "Apply runs as a transaction in a new apply-<time>-<id> directory: backups and journal.json first, then each file is checked against its expected original, replaced atomically and read back. A mismatch or failure restores every written file, marks the journal rolled-back and leaves run state unchanged.",
            "On success it writes receipt.json with every operation's before/after identity and records the applied commit in run state.",
        ),
        next_steps=("Review --dry-run and unresolved types before applying. After apply, import in Unity and repeat field and call probes against the baseline.",),
    )

    def run(a):
        from grea.development.rewrite import merge
        return merge.apply(a.run, a.project, dry_run=a.dry_run, expect_plan=a.expect_plan)
    return _command('rewrite-apply', parser, 'Preview or apply the merged rewrite and Unity managed-reference migrations from a fixed integration commit.', run)


def follow_up_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True)
    parser.add_argument('--after', required=True, help='Merged item the rework follows')
    parser.add_argument('--id', required=True, help='New item id, e.g. B1b-LayoutParity')
    parser.add_argument('--goal-file', required=True, help='Markdown: what acceptance found (paths, numbers) and what must hold')
    parser.add_argument('--title')
    parser.add_argument('--scope', action='append', help='Writable paths (default: those of --after)')
    parser.add_argument('--read', action='append', help='Read-only references (default: those of --after)')

    def run(a):
        from pathlib import Path
        from grea.development.rewrite import scheduler
        goal = Path(a.goal_file).read_text(encoding='utf-8')
        return scheduler.follow_up(a.run, a.after, a.id, goal, title=a.title, scope=a.scope, read=a.read)
    return _command('rewrite-followup', parser, 'Add a rework item behind a merged one from evidence found in acceptance; rerun its phase.', run)


def resolve_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True)
    parser.add_argument('--item', required=True)
    parser.add_argument('--commit', required=True, help='Integration commit that carries the hand-applied result')
    parser.add_argument('--note', required=True)

    def run(a):
        from grea.development.rewrite import scheduler
        return scheduler.resolve(a.run, a.item, a.commit, a.note)
    return _command('rewrite-resolve', parser, 'Mark an item merged whose result was applied by hand on the integration copy.', run)


def wiring_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True, help='Code tree with the exported NativeFieldOwners.cs, e.g. a run integration')
    parser.add_argument('--dry-run', action='store_true')

    def run(a):
        from grea.development.rewrite import wiring
        return wiring.split(a.project, dry_run=a.dry_run)
    return _command('rewrite-wiring', parser, 'Split the exported component wiring into one file per feature folder so rewrite items can own it.', run)


def takeover_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True, help='Unity project exported by GREA (prefabs with RecoveredSourceNode bindings)')
    parser.add_argument('--root', action='append', default=[], help='Asset folder to migrate, relative to the project (default Assets)')
    parser.add_argument('--code', action='append', default=[], help='C# source tree for handler and serialized field declarations (default Assets and Packages)')
    parser.add_argument('--normalized-ir', help='Normalized ir.json: per-button zoomScale/duration (default the source engine defaults)')
    parser.add_argument('--keep-enabled', action='store_true', help='Leave m_Enabled of backing components unchanged')
    parser.add_argument('--report', help='Write the full handler, event and array migration report to this JSON file')
    parser.add_argument('--jobs', type=int)
    parser.add_argument('--dry-run', action='store_true')

    def run(a):
        from grea.development.rewrite import takeover
        return takeover.migrate(a.project, roots=tuple(a.root or ['Assets']), code=a.code or None,
                                normalized_ir=a.normalized_ir, sync_enabled=not a.keep_enabled, dry_run=a.dry_run,
                                jobs=a.jobs, report_path=a.report)
    return _command('rewrite-takeover', parser, 'Move source component events, enabled states, authored arrays and scale-press feedback onto the backing Unity components.', run)


def carriers_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True, help='Unity project exported by GREA (run on a branch or copy)')
    parser.add_argument('--mapping', required=True, help='JSON list of {"carrier": source class id, "script": real component .cs relative to the project}')
    parser.add_argument('--root', action='append', default=[], help='Asset folder to rewrite, relative to the project (default Assets)')
    parser.add_argument('--code', action='append', default=[], help='Folder searched for carrier scripts, relative to the project (default Assets)')
    parser.add_argument('--delete-unused', action='store_true', help='Delete mapped carriers (and .meta) no asset references any more')
    parser.add_argument('--report', help='Write per-target components, fields, overrides and undeclared fields to this JSON file')
    parser.add_argument('--dry-run', action='store_true')

    def run(a):
        from grea.development.rewrite import carriers
        return carriers.adopt(a.project, a.mapping, roots=tuple(a.root or ['Assets']), code=a.code or None,
                              delete_unused=a.delete_unused, dry_run=a.dry_run, report_path=a.report)
    return _command('rewrite-adopt-carriers', parser, 'Move prefab data held by static-field carriers onto the real component scripts that replace them; same file IDs, original field names.', run)


def lifecycle_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--work', required=True, help='Rewrite workspace with GreaRewrite/compile_runtime.py (e.g. a run integration copy)')
    parser.add_argument('--include', action='append', default=[], help='Folder whose hook declarations may be renamed, relative to the workspace (default Assets/)')
    parser.add_argument('--report', help='Write every hook group, skipped reason and changed call site to this JSON file')
    parser.add_argument('--dry-run', action='store_true')

    def run(a):
        from grea.development.rewrite import lifecycle
        return lifecycle.rename(a.work, include=tuple(a.include or ['Assets/']), dry_run=a.dry_run, report_path=a.report)
    return _command('rewrite-lifecycle', parser, 'Rename source-engine lifecycle hooks on MonoBehaviour components to Unity messages with Roslyn; compiles before and after.', run)


def native_runtime_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True, help='Unity project exported by GREA (a copy or the cut branch)')
    parser.add_argument('--root', action='append', default=[], help='Source folder to search, relative to the project (default Assets)')
    parser.add_argument('--report', help='Write the replaced files and every host-only member use to this JSON file')
    parser.add_argument('--dry-run', action='store_true')

    def run(a):
        from grea.development.rewrite import native_runtime
        return native_runtime.install(a.project, roots=tuple(a.root or ['Assets']), dry_run=a.dry_run, report_path=a.report)
    return _command('rewrite-native-runtime', parser, 'Replace exported runtime components that still need the source runtime (animation playback) with native versions; same class and serialized fields.', run)


def forwarder_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--work', required=True, help='Rewrite workspace with GreaRewrite/compile_runtime.py')
    parser.add_argument('--interface', required=True, help='Full metadata name of the interface, e.g. Game.Core.ICoreHost')
    parser.add_argument('--resolve', required=True, help='C# expression resolving the instance per call, {0} = interface type, e.g. Game.Core.Services.Get<{0}>()')
    parser.add_argument('--class', dest='class_name', required=True, help='Generated class as Namespace.Name')
    parser.add_argument('--out', required=True, help='Output .cs file, relative to the workspace or absolute')
    parser.add_argument('--public', action='store_true', help='Make the class public (default internal)')
    parser.add_argument('--dry-run', action='store_true')

    def run(a):
        from grea.development.rewrite import forwarder
        return forwarder.generate(a.work, a.interface, a.resolve, a.class_name, a.out,
                                  accessibility='public' if a.public else 'internal', dry_run=a.dry_run)
    return _command('rewrite-forwarder', parser, 'Generate a class that implements an interface and its bases by forwarding every member to an instance resolved at call time (breaks construction cycles in a composition root).', run)


def cut_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True, help='Exported Unity project or rewrite workspace to cut (use a branch or copy)')
    parser.add_argument('--manifest', required=True, help='JSON: delete, keep, allowReferenced, assemblies, retarget')
    parser.add_argument('--assets', action='append', default=[], help='Asset folder whose prefabs, scenes and assets must not lose a script (repeatable)')
    parser.add_argument('--report', help='Write the deleted folders, asmref and asmdef changes to this JSON file')
    parser.add_argument('--dry-run', action='store_true')

    def run(a):
        from grea.development.rewrite import cut
        return cut.apply(a.project, a.manifest, assets=tuple(a.assets), dry_run=a.dry_run, report_path=a.report)
    return _command('rewrite-cut', parser, 'Delete the transitional layer a manifest names, keep asset-bound scripts, and move kept code and references to successor assemblies.', run)


def diagnostics_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--work', required=True, help='Rewrite workspace with GreaRewrite/compile_runtime.py')
    parser.add_argument('--scope', action='append', default=[], help='Folder relative to the workspace; ok means no error inside any scope (repeatable)')
    parser.add_argument('--depth', type=int, default=5, help='Path segments used to group errors by folder')
    parser.add_argument('--report', help='Write every error with its assembly to this JSON file')
    parser.add_argument('--no-refresh', action='store_true', help='Reuse the generated compile projects instead of running the gate first')

    def run(a):
        from grea.development.rewrite import diagnostics
        return diagnostics.collect(a.work, scopes=tuple(a.scope), depth=a.depth, report_path=a.report, refresh=not a.no_refresh)
    return _command('rewrite-diagnostics', parser, 'Compile every assembly in memory past broken references and count errors per assembly, folder and scope (gate for rebuilding after a cut).', run)


def lifted_residue_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True, help='Unity project or C# source directory to scan')
    parser.add_argument('--scope', action='append', default=[], help='Project-relative C# file or directory (repeatable)')
    parser.add_argument('--rules', help='JSON with liftedResiduePatterns and/or liftedResidueAllowed')
    parser.add_argument('--report', help='Write counts, top files and match examples to this JSON file')

    def run(a):
        import json
        from pathlib import Path
        from grea.development.rewrite import lifted_residue
        config = json.loads(Path(a.rules).read_text(encoding='utf-8')) if a.rules else {}
        return lifted_residue.inspect(a.project, scopes=a.scope, config=config, report_path=a.report)
    return _command('rewrite-lifted-residue', parser, 'Check for machine-lifted C# residue and report counts by assembly.', run)


def serialized_layout_command():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', required=True, help='Baseline Unity project with text assets or a detailed self-comparison JSON report')
    parser.add_argument('--project', required=True, help='Candidate Unity project, rewrite workspace or C# source directory')
    parser.add_argument('--unity-editor', help='Unity Editor installation from which to read the engine reference DLLs')
    parser.add_argument('--reference', action='append', default=[], help='Extra managed reference DLL (repeatable)')
    parser.add_argument('--define', action='append', default=[], help='C# preprocessor symbol for both sides (repeatable)')
    parser.add_argument('--report', help='Write detailed layout and differences to this JSON file')

    def run(a):
        from grea.development.rewrite import serialized_layout
        return serialized_layout.compare(a.baseline, a.project, unity_editor=a.unity_editor, references=a.reference,
                                         defines=a.define, report_path=a.report)
    return _command('rewrite-serialized-layout', parser, 'Compare baseline asset-bound script identities and serialized fields using Roslyn.', run)


def commands():
    return [plan_command(), round_command(), follow_up_command(), resolve_command(), wiring_command(), takeover_command(), carriers_command(), lifecycle_command(), native_runtime_command(), forwarder_command(), cut_command(), diagnostics_command(), run_command(),
            status_command(), verify_command(), check_command(), reset_command(), report_command(), apply_command(),
            lifted_residue_command(), serialized_layout_command()]
