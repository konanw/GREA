"""Command ownership for the code feature."""

HELPERS = ("read_elf_values",)
OPERATIONS = ()
RECOVERY = "grea.features.code.recovery"
DEVELOPMENT = "grea.features.code.development"


def declared_commands():
    from grea.features.adapters import core_commands, helper_commands, stage_commands

    yield from core_commands("code", OPERATIONS)
    yield from helper_commands("code", HELPERS)
    if RECOVERY:
        yield from stage_commands("code", RECOVERY, "recovery")
    if DEVELOPMENT:
        yield from stage_commands("code", DEVELOPMENT, "development")
    from grea.features.adapters import binding_commands

    yield from binding_commands()
    yield foundation_audit_command()
    yield rebase_overlay_command()
    yield serialized_fields_command()
    yield method_fragments_command()
    yield platform_framework_command()
    yield host_imports_command()
    yield provider_overlay_command()
    yield wasm_inspection_command()
    yield wasm_metadata_command()
    from .style_check import command as style_check_command
    yield style_check_command()
    from .wasm_method_diff import command as method_diff_command
    yield method_diff_command()
    yield record_code_command()
    yield record_validation_command()
    yield owner_candidates_command()
    yield method_batches_command()
    yield owner_overlay_command()
    from .native_validation import command as native_command
    yield native_command()
    from .owner_compilation import command as compilation_command
    yield compilation_command()
    yield candidate_corpus_command()
    yield from reviewed_body_commands()
    from .corpus_audit import command as audit_command
    yield audit_command()
    from .corpus_closure import command as closure_command
    yield closure_command()
    from .corpus_replay import commands as replay_commands
    yield from replay_commands()
    yield host_inference_command()
    from .draft_audit import command as draft_audit_command
    yield draft_audit_command()
    yield draft_validation_command()
    yield extract_js_methods_command()
    from .unity_refactor import command as refactor_command, inventory_command, class_shapes_command
    yield refactor_command()
    yield inventory_command()
    yield class_shapes_command()
    from .legacy_rewrite import commands as rewrite_commands
    yield from rewrite_commands()
    from .port import commands as port_commands
    yield from port_commands()
    from .delift import command as delift_command
    yield delift_command()
    yield roundtrip_command()

    yield tidy_command()
    yield proto_client_command()
    yield layer_move_command()
    yield rename_command()
    yield prune_command()



def prune_command():
    import argparse

    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.development.rewrite.prune import rewrite

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Unity project root")
    parser.add_argument("--compilation", action="append", required=True,
                        help="Exact delift-format NAME=MANIFEST; provide Standalone and Editor")
    parser.add_argument("--report", required=True, help="Plan JSON outside the project, reused by --apply")
    parser.add_argument("--keep", help="JSON roots for types, members, files, assemblies and reviewed reflection")
    parser.add_argument("--exclude-editor-roots", action="store_true", help="Omit independent Editor assembly roots")
    parser.add_argument("--exclude-test-roots", action="store_true", help="Omit independent Unity test assembly roots")
    parser.add_argument("--dotnet", help="Path to a local .NET 8 SDK executable")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="Analyze reachability and write a deletion plan")
    mode.add_argument("--apply", action="store_true", help="Verify a reviewed plan, compile both profiles and publish")

    def run(args):
        return rewrite(args.project, args.compilation, args.report, apply=args.apply, keep=args.keep,
                       include_editor=not args.exclude_editor_roots, include_tests=not args.exclude_test_roots,
                       dotnet=args.dotnet)

    return Command("code", "rewrite-prune", (), parser, dict(command="code", action="rewrite-prune"),
                   "Prune unreachable Unity C# declarations and compile both profiles before publishing.",
                   structured(lambda args: development_result(args, operation=run)))


def proto_client_command():
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.development.rewrite.proto_client import generate

    parser = argparse.ArgumentParser()
    parser.add_argument("--semantics", required=True, help="Protocol semantics schema_version 1 JSON")
    parser.add_argument("--codec", required=True, help="Recovered codec description used to generate the server proto")
    parser.add_argument("--config", required=True, help="Project assembly names, aliases and overload predicates")
    parser.add_argument("--proto-path", action="append", required=True, help="Server import root (repeatable)")
    parser.add_argument("--proto", action="append", required=True, help="Game .proto path or quoted glob (repeatable)")
    parser.add_argument("--output", required=True, help="New output directory for Unity sources, libraries and receipt")
    parser.add_argument("--protoc", help="Explicit protoc 34.1 executable")

    def run(args):
        return generate(args.semantics, args.codec, args.config, args.proto_path, args.proto,
                        args.output, executable=args.protoc)

    return Command("code", "rewrite-proto-client", (), parser,
                   dict(command="code", action="rewrite-proto-client"),
                   "Generate a Unity standard WebSocket client and legacy protocol projections.",
                   structured(lambda args: development_result(args, operation=run)))


def _complexity_arguments(parser):
    from grea.development.rewrite.complexity import LIMITS

    arguments = []
    for flag, _, default, label in LIMITS:
        parser.add_argument("--" + flag, type=int, default=default,
                            help=f"{label} allowed in a rewrite candidate (default: {default})")
        arguments.append(flag.replace("-", "_"))
    return arguments


def layer_move_command():
    import argparse

    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.development.rewrite.layer_move import rewrite

    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="Read-only Unity project root")
    parser.add_argument("--compilation", required=True, help="Standalone compilation manifest")
    parser.add_argument("--editor-compilation", required=True, help="Editor compilation manifest")
    parser.add_argument("--standalone-platform", required=True, help="Unity asmdef platform name for the Standalone manifest")
    parser.add_argument("--rules", required=True, help="JSON assembly layers, allowed references and classification rules")
    parser.add_argument("--plan", required=True, help="Write the layer-plan.json receipt outside the project and output")
    parser.add_argument("--overrides", help="Reviewed JSON with a type ID to layer or null mapping in overrides")
    parser.add_argument("--script-baseline", help="Reviewed JSON allowlist of unresolved MonoScript pointer occurrences")
    parser.add_argument("--preserve-dependencies", action="store_true",
                        help="Prototype: preserve an admissible endpoint when the other dependency group must stay")
    parser.add_argument("--transforms", help="Reviewed JSON selecting codec extraction, shared values and numeric merging")
    parser.add_argument("--coupling-evidence", help="Write typed Roslyn dependency evidence to a separate gzip JSONL file")
    parser.add_argument("--dotnet", help="Path to a local .NET 8 SDK executable")
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--dry-run", action="store_true", help="Plan and verify without publishing")
    destination.add_argument("--output", help="New Unity project directory published after all checks pass")

    def run(args):
        return rewrite(args.project, args.compilation, args.editor_compilation, args.rules, args.plan,
                       platform=args.standalone_platform, overrides=args.overrides, script_baseline=args.script_baseline,
                       output=args.output, preserve_dependencies=args.preserve_dependencies,
                       coupling_evidence=args.coupling_evidence, toolchain=args.dotnet, transforms=args.transforms)

    return Command("code", "rewrite-layer-move", (), parser, dict(command="code", action="rewrite-layer-move"),
                   "Classify C# by Unity layer and verify whole-group moves before publishing a project copy.",
                   structured(lambda args: development_result(args, operation=run)))


def tidy_command():
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.development.rewrite.tidy import RULES, rewrite

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="C# source directory covered by the compilation manifest")
    parser.add_argument("--compilation", required=True, help="JSON with exact per-assembly sources, references and compiler options")
    parser.add_argument("--report", required=True, help="JSON compile receipt and method samples outside the source/output trees")
    parser.add_argument("--name-map", help="Separate JSON name map (default: append .names.json to --report)")
    parser.add_argument("--enable-rule", action="append", choices=RULES, default=[],
                        help="Restrict cleanup to these rules (repeatable, default: all)")
    parser.add_argument("--disable-rule", action="append", choices=RULES, default=[],
                        help="Exclude a rule from the enabled set (repeatable)")
    complexity_args = _complexity_arguments(parser)
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", help="New directory for the verified source tree")
    destination.add_argument("--in-place", action="store_true", help="Apply verified edits to the source directory")
    destination.add_argument("--dry-run", action="store_true", help="Rewrite and compile without publishing source files")

    def run(args):
        return rewrite(args.source, args.compilation, args.report, output=args.output, in_place=args.in_place,
                       dry_run=args.dry_run, enabled=args.enable_rule, disabled=args.disable_rule, name_map=args.name_map,
                       **{name: getattr(args, name) for name in complexity_args})

    return Command("code", "rewrite-tidy", (), parser, dict(command="code", action="rewrite-tidy"),
                   "Clean decompiled C# with selectable Roslyn rules and compile before publishing.",
                   structured(lambda args: development_result(args, operation=run)))


# Command declarations for algorithms that live in grea.recovery.code; parameters,
# aliases and handlers stay here, the algorithm stays in its recovery module.


def candidate_corpus_command():
    from grea.recovery.code.wasm.candidate_corpus import export
    from .corpus_closure import compiler_runner
    import argparse,bisect,hashlib,json,re,time
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--jobs',type=int,default=1)
    def run(args):
        return export(args, run_tool=compiler_runner(120))
    return Command('code','export-candidate-corpus',(),parser,dict(command='code',action='export-candidate-corpus'),'Export every pinned in-scope source owner in resumable complete-family batches; index every method and gap by module, without project adoption.',structured(lambda args:development_result(args,operation=run)))



def reviewed_body_commands():
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.recovery.code.gap_catalog import families
    from . import reviewed_bodies

    actions = (
        ("gap-packages", reviewed_bodies.packages, "Prepare self-contained WASM method gap review packages."),
        ("gap-families", families, "Classify candidate method gaps by typed-object-ir root blocker."),
        ("apply-reviewed-bodies", reviewed_bodies.apply, "Materialize reviewed C# method and constructor edits in a fresh source overlay."),
        ("collect-reviewed", reviewed_bodies.collect, "Build a pinned source request with reviewed method bodies for fixed corpus replay."),
        ("export-scoped-corpus", reviewed_bodies.export_scoped, "Export explicitly selected type indices from a pinned corpus request."),
    )

    def handler(operation):
        return structured(lambda args: development_result(args, operation=operation))

    for action, operation, description in actions:
        parser = argparse.ArgumentParser()
        parser.add_argument("--manifest", required=True, help="Pinned JSON request")
        parser.add_argument("--expected-manifest", required=True, help="SHA-256 of the exact JSON request bytes")
        parser.add_argument("--output", required=True, help="Fresh output directory")
        if action == "export-scoped-corpus":
            parser.add_argument("--type-index", type=int, action="append", required=True,
                                help="TypeDef index to export; repeat for each selected type")
            parser.add_argument("--drop-reviews", action="store_true",
                                help="Omit in-scope reviews as well for a generator-only comparison")
            parser.add_argument("--jobs", type=int, default=1)
        yield Command("code", action, (), parser, dict(command="code", action=action),
                      description, handler(operation))

def foundation_audit_command():
    from grea.recovery.code.wasm.foundation_audit import audit
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','project','output'):parser.add_argument('--'+name,required=True)
    return Command('code','audit-foundation',(),parser,dict(command='code',action='audit-foundation'),'Reconcile exact source declarations, historical code and current script bytes.',structured(lambda a:development_result(a,operation=audit)))


def method_batches_command():
    from grea.recovery.code.wasm.method_batches import prepare
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    return Command('code','plan-method-batches',(),parser,dict(command='code',action='plan-method-batches'),'Partition pinned source methods into complete balanced batch scopes; not generation or adoption.',structured(lambda args:development_result(args,operation=prepare)))


def method_fragments_command():
    from grea.recovery.code.wasm.method_fragments import prepare
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    return Command('code','prepare-method-fragments',(),parser,dict(command='code',action='prepare-method-fragments'),'Prepare source-bound C# method bodies from explicit method indices or serialized Unity listener evidence.',structured(lambda a:development_result(a,operation=prepare)))


def owner_candidates_command():
    from grea.recovery.code.wasm.owner_candidates import prepare
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):
        parser.add_argument('--'+name, required=True)
    return Command('code','prepare-owner-candidates',(),parser,dict(command='code',action='prepare-owner-candidates'),'Prepare bounded whole-owner source candidates with explicit missing behavior and source-bound state bodies; never auto-adopt.',structured(lambda args: development_result(args,operation=prepare)))


def owner_overlay_command():
    from grea.recovery.code.wasm.owner_overlay import prepare
    import argparse,bisect,hashlib,json,re
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('project','manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    return Command('code','prepare-owner-overlay',(),parser,dict(command='code',action='prepare-owner-overlay'),'Prepare pinned original owner/assembly/GUID mappings and method signatures from generated candidates; no project adoption or behavior claim.',structured(lambda args:development_result(args,operation=prepare)))


def platform_framework_command():
    from grea.recovery.code.wasm.platform_framework import prepare
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    return Command('code','prepare-platform-framework',(),parser,dict(command='code',action='prepare-platform-framework'),'Prepare exact platform interfaces and scoped basic implementations, preserving unsupported SDK entries explicitly.',structured(lambda a:development_result(a,operation=prepare)))


def rebase_overlay_command():
    from grea.recovery.code.wasm.rebase_overlay import prepare
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for name in ('manifest', 'expected-manifest', 'project', 'output'):
        parser.add_argument('--' + name, required=True)
    return Command('code', 'rebase-method-overlay', (), parser,
                   dict(command='code', action='rebase-method-overlay'),
                   'Revalidate historical source bodies and prepare an overlay preserving current script GUIDs.',
                   structured(lambda a: development_result(a, operation=prepare)))


def record_code_command():
    from grea.recovery.code.wasm.record_code import prepare
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):
        parser.add_argument('--'+name,required=True)
    return Command('code','prepare-record-code',(),parser,dict(command='code',action='prepare-record-code'),'Generate complete source-bound record codecs and data holders without executing source or adopting a project.',structured(lambda args:development_result(args,operation=prepare)))


def record_validation_command():
    from grea.recovery.code.wasm.record_validation import prepare
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    return Command('code','prepare-record-validation',(),parser,dict(command='code',action='prepare-record-validation'),'Prepare independent numeric record wire/state validation for Unity without executing source or adopting a project.',structured(lambda args:development_result(args,operation=prepare)))


def serialized_fields_command():
    from grea.recovery.code.wasm.serialized_fields import compare
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for name in ('before', 'expected-before', 'after', 'expected-after', 'output'):
        parser.add_argument('--' + name, required=True)
    return Command('code', 'compare-serialized-fields', (), parser,
                   dict(command='code', action='compare-serialized-fields'),
                   'Compare native serialized fields without counting internal reference IDs as asset changes.',
                   structured(lambda a: development_result(a, operation=compare)))


def wasm_inspection_command():
    from grea.recovery.code.wasm.wasm_inspection import inspect
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for name in ('manifest', 'expected-manifest', 'output'):
        parser.add_argument('--'+name, required=True)
    parser.add_argument('--csharp-view', action='store_true', help='Also extract selected native-ABI C# from the original module with wasm2usharp.')
    return Command('code', 'inspect-wasm-functions', (), parser, dict(command='code', action='inspect-wasm-functions'), 'Inspect pinned WASM functions with WABT and optional wasm2usharp C# views.', structured(lambda args: development_result(args, operation=inspect)))


def wasm_metadata_command():
    from grea.recovery.code.wasm.wasm_metadata import inspect
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):
        parser.add_argument('--'+name,required=True)
    return Command('code','inspect-wasm-metadata',(),parser,dict(command='code',action='inspect-wasm-metadata'),'Resolve pinned IL2CPP v29 wasm32 type/method/generic usages, string literals and static-array blobs without execution.',structured(lambda args:development_result(args,operation=inspect)))


def draft_validation_command():
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.recovery.code.js.code_draft_validation import prepare
    parser=argparse.ArgumentParser()
    for key in ('audit','expected-audit','template-project','output'):
        parser.add_argument('--'+key,required=True)
    parser.add_argument('--dynamic-binder',action='store_true',help='Use a dedicated candidate assembly with a scoped standard Microsoft.CSharp reference; Editor validation only.')
    parser.add_argument('--assembly-reference',action='append',default=[],help='Explicit Unity assembly name required by the dedicated candidate assembly; requires --dynamic-binder.')
    def run(args):return prepare(args.audit,args.expected_audit,args.template_project,args.output,
                                dynamic_binder=args.dynamic_binder,assembly_references=args.assembly_reference)
    return Command('code','prepare-draft-validation',(),parser,
                   dict(command='code',action='prepare-draft-validation'),
                   'Stage every audited C# draft in an isolated Unity diagnostic project; never adopt into the template.',
                   structured(lambda args:development_result(args,operation=run)))


def host_inference_command():
    from grea.recovery.code.js.host_inference import run
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for key in ('source', 'manifest', 'output'):
        parser.add_argument('--' + key, required=True)
    return Command('code', 'infer-hosts', (), parser,
                   dict(command='code', action='infer-hosts'),
                   'Infer pinned JS host types and complete method contracts; unresolved constraints block emission.',
                   structured(lambda args: development_result(args, operation=run)))


def provider_overlay_command():
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.recovery.code.wasm.provider_member_overlay import prepare
    parser = argparse.ArgumentParser()
    for name in ('manifest', 'expected-manifest', 'unity-editor', 'output'):
        parser.add_argument('--'+name, required=True)
    return Command('code', 'overlay-provider-members', (), parser,
                   dict(command='code',action='overlay-provider-members'),
                   'Apply selected compiled members to a pinned managed provider while retaining its existing implementation.',
                   structured(lambda args: development_result(args, operation=prepare)))


def host_imports_command():
    import argparse
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.recovery.code.wasm.host_imports import prepare

    parser = argparse.ArgumentParser()
    for name in ('manifest', 'expected-manifest', 'output'):
        parser.add_argument('--' + name, required=True)
    return Command('code', 'recover-wasm-host-imports', (), parser, dict(command='code', action='recover-wasm-host-imports'),
                   'Bind WASM imports to original JavaScript and emit Unity callback slots or a macOS Mono host.',
                   structured(lambda args: development_result(args, operation=prepare)))

def extract_js_methods_command():
    import argparse
    from grea.contracts.command import Command, structured
    from grea.recovery.code.js.method_projection import extract

    parser = argparse.ArgumentParser()
    parser.add_argument("--package", required=True, help="Recovered Unity package with an indexed Cocos source corpus")
    parser.add_argument("--selection", required=True, help="JSON method selectors and lexical parameter names")
    parser.add_argument("--expected-index", help="Expected SHA256 of Analysis/Code/code-index.json")
    parser.add_argument("--out", required=True, help="New output directory for the JS factories and source ranges")
    def run(args):
        return extract(args.package, args.selection, args.out, args.expected_index), 0
    return Command("code", "extract-js-methods", (), parser, dict(command="code", action="extract-js-methods"),
                   "Extract byte-verified assigned JavaScript methods from indexed Cocos modules.", structured(run))


def roundtrip_command():
    import argparse

    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.development.rewrite.roundtrip import DEFAULT_LOCAL_NAMES, LOCAL_NAMES, rewrite

    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="C# source directory covered by the compilation manifest")
    parser.add_argument("--compilation", required=True, help="The same explicit compilation manifest as rewrite-delift")
    parser.add_argument("--report", required=True, help="JSON receipt with assembly, file, gap and complexity results")
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--dry-run", action="store_true", help="Compile the candidate without publishing")
    destination.add_argument("--output", help="New directory for the verified source tree")
    destination.add_argument("--in-place", action="store_true", help="Apply verified edits to the source tree")
    parser.add_argument("--marker", action="append", help="Literal residue marker, repeatable; replaces the defaults")
    parser.add_argument("--local-names", choices=LOCAL_NAMES, default=DEFAULT_LOCAL_NAMES,
                        help="ILSpy local naming policy (default: pdb-except-lifted)")
    parser.add_argument("--exclude-assembly", action="append", default=[], help="Case-sensitive assembly name or glob, repeatable")
    parser.add_argument("--exclude-glob", action="append", default=[], help="Case-sensitive source-relative path glob, repeatable")
    parser.add_argument("--allow-errors-in", action="append", default=[],
                        help="Preserve marked members in matching source paths (repeatable glob); still requires successful compilation")
    parser.add_argument("--gap-marker", action="append",
                        help='Literal gap marker, repeatable; replaces GreaGap, NotSupportedException("GREA and GreaGapException')
    complexity_args = _complexity_arguments(parser)

    def run(args):
        return rewrite(args.source, args.compilation, args.report, dry_run=args.dry_run, output=args.output,
                       in_place=args.in_place, markers=args.marker, local_names=args.local_names,
                       exclude_assembly=args.exclude_assembly,
                       exclude_glob=args.exclude_glob, allow_errors_in=args.allow_errors_in, gap_markers=args.gap_marker,
                       **{name: getattr(args, name) for name in complexity_args})

    return Command("code", "rewrite-roundtrip", (), parser, dict(command="code", action="rewrite-roundtrip"),
                   "Optimize and decompile C# into its original file layout, then compile before publishing.",
                   structured(lambda args: development_result(args, operation=run)))


def rename_command():
    import argparse

    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.development.rewrite.rename import rewrite

    parser = argparse.ArgumentParser()
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--plan", action="store_true", help="Inventory and write a reviewable map without changing inputs")
    action.add_argument("--apply", action="store_true", help="Stage and verify the map before updating both isolated trees")
    parser.add_argument("--project", required=True, help="Unity project with text-serialized assets")
    parser.add_argument("--suite", required=True, help="Progression suite manifest below --scenario-root")
    parser.add_argument("--scenario-root", required=True, help="Root directory of the copied suite and referenced scenarios")
    parser.add_argument("--suite-path-root", help="Original absolute path prefix to rebase onto --scenario-root")
    parser.add_argument("--map", required=True, help="Output map for plan or reviewed input map for apply")
    parser.add_argument("--report", required=True, help="JSON receipt outside both input trees")
    parser.add_argument("--review", help="Grouped review output (default: review-by-window.json beside --report)")
    parser.add_argument("--allow-review", action="store_true", help="Apply verified entries only when every retained review item has a classification and reason")
    parser.add_argument("--source-commit", help="Git commit that the project snapshot was copied from")
    parser.add_argument("--resource-prefix", help="Window Resources key prefix (default: UI)")
    parser.add_argument("--domain", help="Override the inferred window ID domain")
    parser.add_argument("--window-base", action="append", default=[], help="Window base class (repeatable, default: UIWindow)")
    parser.add_argument("--navigation-source", help="Project-relative C# source containing the typed window navigation hooks")
    parser.add_argument("--source", help="Base for relative manifest source paths (default: --project)")
    parser.add_argument("--compilation", action="append", default=[], metavar="NAME=MANIFEST",
                        help="Delift-format compiler inputs. Apply requires both Standalone and Editor")
    parser.add_argument("--dotnet", help="Explicit .NET 8 executable used for compilation and Roslyn")

    def run(args):
        return rewrite(args.project, args.suite, args.scenario_root, args.map, args.report, apply=args.apply,
                       suite_path_root=args.suite_path_root, source_commit=args.source_commit,
                       resource_prefix=args.resource_prefix, domain=args.domain, window_bases=args.window_base, source=args.source,
                       compilation=args.compilation, dotnet=args.dotnet, review_path=args.review,
                       allow_review=args.allow_review, navigation_source=args.navigation_source)

    return Command("code", "rewrite-rename", (), parser, dict(command="code", action="rewrite-rename"),
                   "Plan and verify coordinated Unity window, resource, node, C# and QA selector renames.",
                   structured(lambda args: development_result(args, operation=run)))
