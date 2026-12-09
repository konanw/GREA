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
    yield wasm_inspection_command()
    yield wasm_metadata_command()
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
    from .corpus_audit import command as audit_command
    yield audit_command()
    from .corpus_closure import command as closure_command
    yield closure_command()
    yield host_inference_command()
    from .draft_audit import command as draft_audit_command
    yield draft_audit_command()
    yield draft_validation_command()


# Command declarations for algorithms that live in grea.recovery.code; parameters,
# aliases and handlers stay here, the algorithm stays in its recovery module.


def candidate_corpus_command():
    from grea.recovery.code.wasm.candidate_corpus import export
    import argparse,bisect,hashlib,json,re,time
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser=argparse.ArgumentParser()
    for name in ('manifest','expected-manifest','output'):parser.add_argument('--'+name,required=True)
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--jobs',type=int,default=1)
    return Command('code','export-candidate-corpus',(),parser,dict(command='code',action='export-candidate-corpus'),'Export every pinned in-scope source owner in resumable complete-family batches; index every method and gap by module, without project adoption.',structured(lambda args:development_result(args,operation=export)))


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
    return Command('code','prepare-method-fragments',(),parser,dict(command='code',action='prepare-method-fragments'),'Export exact constant or instance-state member bodies and native validation support without inventing owner types.',structured(lambda a:development_result(a,operation=prepare)))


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
    return Command('code', 'inspect-wasm-functions', (), parser, dict(command='code', action='inspect-wasm-functions'), 'Statically inspect pinned WASM functions with WABT; never execute source.', structured(lambda args: development_result(args, operation=inspect)))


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
