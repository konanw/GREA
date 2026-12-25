"""Canonical CLI/MCP contracts. Catalogs and advertised schemas derive from here."""
from grea import __version__
from .asset_library import KINDS as ASSET_KINDS

MODES = ('recover', 'port', 'fix', 'reskin', 'evolve', 'refactor', 'performance', 'deliver', 'maintain', 'assess', 'evidence', 'research', 'feature', 'tuning', 'prototype', 'operate', 'test')
DIMENSIONS = ('rules', 'runtime', 'visual', 'identity', 'performance', 'platform', 'native')
KINDS = ('original_static', 'original_runtime', 'candidate_runtime', 'approved_design', 'test_report', 'build_manifest')

def obj(properties=None, required=()):
    return {'type': 'object', 'properties': properties or {}, 'required': list(required), 'additionalProperties': False}

def string(description='', enum=None):
    out = {'type': 'string', 'minLength': 1, 'description': description}
    if enum is not None: out['enum'] = list(enum)
    return out

def integer(default, minimum=1, maximum=None, *, description=''):
    out = {'type': 'integer', 'minimum': minimum, 'default': default}
    if maximum is not None: out['maximum'] = maximum
    if description: out['description'] = description
    return out

def array(items, description=''):
    out = {'type': 'array', 'items': items}
    if description: out['description'] = description
    return out

PATH = string('Explicit local path; do not substitute a historical path.')
TOOL = string('Exact tool ID from list_tools; no implicit provider substitution.')
CASE = string('Project .grea case directory, or its owning project directory.')

_WORKFLOW_INPUT = {
    'mode': string('Task intent used to select the workflow and its required evidence.', enum=MODES),
    'source_engine': string('Engine of the supplied source. Use unknown until established.',
                            enum=('unknown','unity','cocos','laya','other')),
    'engine_version': string('Observed source engine version, when known.'),
    'source_format': string('Source artifact format, such as apk, xapk or il2cpp.'),
    'target_platform': string('Requested delivery platform, such as Android or Windows.'),
    'acceptance_profile': string('Acceptance scope for the task and the evidence it must produce.',
                                 enum=('scoped','migration_no_regression','final_native_exit')),
}
_REVISION_ID = string('Exact case revision ID. Omit to use the current revision.')
_CAPTURE_LIMITS = {
    'max_output_bytes': integer(16777216, 1024, 1073741824,
                                description='Combined stdout and stderr byte limit for the process.'),
    'max_inline_bytes': integer(32768, 256, 1048576,
                                description='Maximum bytes inlined per captured stream in the receipt.'),
}

CONTRACTS = {
 'command_catalog': (
     'Discover GREA commands and their parser-derived parameters. Provide module and action for an exact query, '
     'or action alone to search all modules by exact action name.',
     obj({
         'module': string('Module ID, for example prefab. Omit to search across modules.'),
         'action': string('Exact action name, for example intake-plan. Omit to list all actions in scope.'),
     }), []),
 'session': ('Inspect grea identity, catalog digest and readiness without launching providers; optionally check an installed Skill.', obj({'skill_dir': PATH}), []),
 'list_tools': (
     'List the complete registered provider/helper inventory, including unavailable entries.',
     obj({'category': string('Filter by exact registry category. Omit to list all registered tools.')}), []),
 'describe_tool': ('Read one registered tool contract, effects, command and limitations.', obj({'tool_id': TOOL}, ['tool_id']), []),
 'doctor': (
     'Inspect installation presence; only run explicit selected version/help probes when probe=true.',
     obj({'tool_ids': array(TOOL, 'Tool IDs to inspect. Required when probe is true.'),
          'probe': {'type': 'boolean', 'default': False,
                    'description': 'Run the selected tools’ version/help probes. The default only checks presence.'}}),
     ['process_when_probe_requested']),
 'inspect_target': (
     'Inventory a supplied artifact with content digests and explicit partial coverage; never execute it.',
     obj({'path': PATH,
          'max_files': integer(1000, 1, 100000, description='Maximum number of files to inventory.'),
          'max_bytes': integer(268435456, 1, 17179869184, description='Total byte budget for content hashing.')},
         ['path']), ['filesystem_read']),
 'plan_workflow': (
     'Select source/target-specific analysis, client or Go backend steps, dimensions and references; does not execute the plan.',
     obj(dict(_WORKFLOW_INPUT), ['mode']), []),
 'run_tool': (
     'Run one exact registered command with explicit argv and a new log directory; preserve nonzero/timeout/partial outcomes. Does not grant approval or assert game parity.',
     obj({'tool_id': TOOL,
          'arguments': array({'type': 'string'}, 'Ordered argv entries to append to the registered command.'),
          'working_directory': string('Optional existing absolute cwd; default is the new run directory. argv is never guessed or rewritten.'),
          'run_dir': string('New directory for this attempt’s logs and receipt. Its parent must already exist.'),
          'timeout_seconds': integer(120, 1, 3600, description='Maximum process runtime in seconds.'),
          **_CAPTURE_LIMITS}, ['tool_id','arguments','run_dir']),
     ['process','filesystem_write','provider_declared_effects']),
 'init_case': (
     'Create a project-local immutable baseline and explicit required acceptance dimensions. Existing cases are not overwritten.',
     obj({'project_dir': PATH, 'source': PATH, 'mode': _WORKFLOW_INPUT['mode'],
          'required_dimensions': array(string(enum=DIMENSIONS), 'Acceptance dimensions required by this case.'),
          **{key: value for key, value in _WORKFLOW_INPUT.items() if key != 'mode'}},
         ['project_dir','source','mode']), ['filesystem_write']),
 'add_evidence': (
     'Register an existing evidence file and its source/candidate role with a verified digest. The role is caller-declared, not authenticated original gameplay.',
     obj({'case_dir': CASE, 'kind': string('Evidence role assigned by the caller.', enum=KINDS), 'path': PATH,
          'description': string('What the artifact records and how it supports the case.'),
          'revision_id': _REVISION_ID,
          'run_instance': string('Caller-provided identity of the run that produced the artifact.')},
         ['case_dir','kind','path','description']), ['filesystem_read','filesystem_write']),
 'record_verification': (
     'Record an explicit reviewer verdict for one dimension, bound to existing evidence IDs. It records a claim; it does not run tests or inspect images.',
     obj({'case_dir': CASE, 'dimension': string('Acceptance dimension being reviewed.', enum=DIMENSIONS),
          'status': string('Reviewer verdict for this dimension.', enum=('passed','failed','not_run','not_applicable')),
          'evidence_ids': array(string(), 'Unique IDs of existing evidence records in this case.'),
          'note': string('Reviewer’s rationale for the verdict.'), 'revision_id': _REVISION_ID},
         ['case_dir','dimension','status','evidence_ids','note']), ['filesystem_write']),
 'case_status': (
     'Recheck source/evidence integrity and report declared verdicts, missing coverage and contradictions. Static evidence cannot substitute for runtime/visual proof.',
     obj({'case_dir': CASE, 'revision_id': _REVISION_ID,
          'max_hash_bytes': {'type': 'integer', 'minimum': 1, 'maximum': 68719476736,
                             'description': 'Total byte budget for rehashing artifacts during the integrity check.'}},
         ['case_dir']), ['filesystem_read']),
}

CONTRACTS['start_case_revision'] = (
 'Freeze an explicit candidate selection and optional build identity as a new immutable revision; preserves old records.',
 obj({'case_dir': CASE, 'candidate_root': PATH,
      'candidate_files': dict(array(PATH, 'File or directory selections relative to candidate_root.'),
                              minItems=1, maxItems=1000, uniqueItems=True),
      'platform': string('Target platform this candidate revision represents.'),
      'qa_profile': string('QA profile identifier to bind to the revision.'),
      'build_manifest': string('Build manifest file. Supply together with build_id.'),
      'build_id': string('Build identifier. Supply together with build_manifest.'),
      'source': PATH,
      'mode': string('Workflow intent for the revision. Omit to retain the case intent.', enum=MODES),
      'required_dimensions_override': dict(array(string(enum=DIMENSIONS), 'Explicit acceptance dimensions for this revision, subject to mandatory dimensions.'),
                                           minItems=1, uniqueItems=True)},
     ['case_dir','candidate_root','candidate_files','platform','qa_profile']),
 ['filesystem_read','filesystem_write'])

for operation in ('plan_workflow','init_case'):
    CONTRACTS[operation][1]['properties'].update(
        target_engine=dict(string('Requested client engine. Use none for a backend-only target.',
                                  enum=('unity','none')), default='unity'),
        backend=dict(string('Requested backend target. Use go to include Go service work.',
                            enum=('none','go')), default='none'),
    )

CONTRACTS['plan_workflow'][1]['properties']['legacy_steps'] = {
    'type': 'boolean', 'default': False,
    'description': 'Show extraction first for package evidence plans; keep all readiness checks and conditional commands.',
}

from .lifecycle import STAGES, WORK_MODES, DELIVERY
from .change import documents as change_documents
for operation in ('plan_workflow','init_case','start_case_revision'):
    CONTRACTS[operation][1]['properties'].update(
        lifecycle_stage=string('Explicit lifecycle stage, when refining the stage inferred from mode.', enum=STAGES),
        work_mode=string('Work mode declaring the allowed kind of change within the selected task.', enum=WORK_MODES),
        delivery_level=string('Requested deliverable level for the selected stage.', enum=DELIVERY),
        change_contract=dict(change_documents()['change-contract.schema.json'],
                             description='Explicit baseline, allowed changes and verification for a declared change workflow.'),
    )

# Typed Unity outcomes reuse existing adapters; generic argv remains only the compatibility/advanced surface.
_RUN = {k: v for k, v in CONTRACTS['run_tool'][1]['properties'].items() if k in ('run_dir','timeout_seconds','max_output_bytes','max_inline_bytes')}
CONTRACTS.update({
 'audit_unity_dependencies': (
     'Audit a Unity Assets text-GUID dependency closure from explicit root assets. Dynamic references still require Editor verification.',
     obj(dict(_RUN, assets=PATH,
              roots=dict(array(string(), 'Root asset paths relative to Assets, where dependency traversal starts.'), minItems=1),
              output=PATH), ['assets','roots','output','run_dir']), ['filesystem_read','filesystem_write','process']),
 'snapshot_unity_assets': ('Snapshot Unity asset paths, GUIDs, contents and Resources keys without moving assets or modifying Unity.', obj(dict(_RUN, assets=PATH, output=PATH), ['assets','output','run_dir']), ['filesystem_read','filesystem_write','process']),
 'compare_gameplay_traces': (
     'Find the first divergence between two ordered gameplay JSONL traces at explicit JSON Pointer fields. Does not establish correct sampling or reorder concurrent events.',
     obj(dict(_RUN, before=PATH, after=PATH,
              fields=dict(array({'type': 'string'}, 'JSON Pointers to compare in each ordered record.'), minItems=1)),
         ['before','after','fields','run_dir']), ['filesystem_read','filesystem_write','process']),
 'inspect_numeric_texture': (
     'Validate raw floating-point texture bytes (VAT/numeric maps); ordinary PNG imagery is not equivalent numeric evidence.',
     obj(dict(_RUN, source=PATH,
              width=integer(1, description='Raw texture width in pixels.'),
              height=integer(1, description='Raw texture height in pixels.'),
              channels=integer(4, 1, 4, description='Number of interleaved channels per pixel.'),
              dtype=string('Floating-point encoding of each channel.', enum=('f16','f32')),
              endian=dict(string('Byte order of each floating-point sample.', enum=('little','big')), default='little'),
              candidate=PATH), ['source','width','height','channels','dtype','run_dir']),
     ['filesystem_read','filesystem_write','process']),
})

# Static inspection and generation have separate operation and plan contracts.
from .unity_project import documents as unity_documents, capability_matrix
_PROFILE = dict(PATH, default='grea-project.json',
                description='Project-root-relative profile JSON path; absolute paths are rejected.')
_UNITY_INPUT = {
    'project_root': PATH,
    'profile': _PROFILE,
    'mode': dict(string('Project workflow to validate or plan.', enum=('new','adopt','refactor')), default='adopt'),
    'scope': dict(array(string(), 'Non-overlapping Unity-relative paths under Assets, Packages or ProjectSettings. Required for refactor.'),
                  minItems=1, maxItems=100, uniqueItems=True),
    'baseline': string('Project-root-relative existing file within evidenceRoot; caller-declared behavioral baseline.'),
    'max_files': integer(2000, 1, 100000, description='File count budget for static project inspection.'),
    'max_bytes': integer(67108864, 1, 1073741824, description='Byte budget for static project inspection.'),
}
CONTRACTS.update({
 'validate_unity_project': ('Read-only profile/path/dependency/assembly checks. No Unity launch, writes or runtime acceptance.', obj(_UNITY_INPUT, ['project_root']), ['filesystem_read']),
 'plan_unity_project': (
     'Create a deterministic design-only Unity plan on stdout. No generation or project writes; generationReady is always false for this read-only operation.',
     obj(dict(_UNITY_INPUT, expected_plan_id={'type': 'string', 'pattern': '^[0-9a-f]{64}$',
                                            'description': 'Expected planId from a prior design plan, checked for drift.'}),
         ['project_root']), ['filesystem_read']),
})

_GEN = {'project_root': PATH, 'profile': _PROFILE}
_GEN_RUN = dict(_GEN, run_dir=string('Project-root-relative new evidence directory, or exact previous run for recovery.'),
                timeout_seconds=integer(240, 1, 3600, description='Maximum Unity Editor process runtime in seconds.'),
                **_CAPTURE_LIMITS)
CONTRACTS.update({
 'plan_unity_generation': (
     'Plan create-only recipe or read-only adopt. No Unity process or writes.',
     obj(dict(_GEN, mode=dict(string('Plan a new project recipe or inspect an existing project for adoption.',
                                    enum=('new','adopt')), default='new')), ['project_root']), ['filesystem_read']),
 'generate_unity_project': (
     'Generate a new staged Unity project with Editor-created prefabs, verify and publish. Existing owned projects are verified without overwrites.',
     obj(dict(_GEN_RUN, plan_id={'type': 'string', 'pattern': '^[0-9a-f]{64}$',
                                'description': 'Exact planId from plan_unity_generation for these project inputs.'}),
         ['project_root','run_dir','plan_id']), ['filesystem_read','filesystem_write','process']),
 'recover_unity_generation': ('Resume a specific interrupted generation run after identity checks. Conflicts are retained; no automatic deletion or overwrite.', obj(_GEN_RUN, ['project_root','run_dir']), ['filesystem_read','filesystem_write','process']),
})

_ASSETS = {'index': string('Directory written by index_assets.'),
           'assets': dict(array(string('Number or path of an asset, as search_assets shows it.'), 'Chosen assets.'), minItems=1, maxItems=200)}
CONTRACTS.update({
 'index_assets': (
     'Index a directory of exported assets: kind, name, category, size, faces, bones, clips and the references between files. The directory is only read.',
     obj({'source': PATH, 'output': string('Directory for the index, outside of the source: new, or that of an earlier index, which is brought up to date.'),
          'config': string('Optional file with categories, synonyms and sources (asset-library.schema.json).'),
          'check': {'type': 'boolean', 'default': False, 'description': 'Only compare the directory with the index.'}}, ['source','output']), ['filesystem_read','filesystem_write']),
 'search_assets': (
     'Search an asset index by words, kind, category, size, faces, bones or length. Without a condition: an overview. With asset: all about one.',
     obj({'index': _ASSETS['index'], 'words': dict(string('Words that all have to be in the path, the name or a clip.'), minLength=0),
          'asset': string('Number or path of one asset to show with what it uses and what uses it.'),
          'kinds': array(string(enum=ASSET_KINDS), 'Only these kinds.'),
          'categories': array(string(), 'Only these categories of the configuration.'), 'package': string('Part of the name of the package it was exported from.'),
          'textured': {'type': 'boolean', 'description': 'Only models with, or without, a texture.'}, 'animated': {'type': 'boolean', 'description': 'Only files with, or without, clips.'},
          **{name: {'type': 'number', 'minimum': 0, 'description': text} for name, text in (
              ('min_triangles','Fewest triangles.'), ('max_triangles','Most triangles.'), ('min_bones','Fewest bones.'), ('min_size','Smallest longer side of a picture.'),
              ('max_size','Largest longer side of a picture.'), ('min_seconds','Shortest sound or clip.'), ('max_seconds','Longest sound or clip.'))},
          'limit': integer(20, 1, 200, description='Assets shown.'), 'offset': integer(0, 0, description='Assets to skip.')}, ['index']), ['filesystem_read']),
 'preview_assets': (
     'Show up to 40 assets of an index on one sheet: pictures as they are, models from the front and the back, clips at three moments. Models need Blender. Open the returned files to see them.',
     obj({**_ASSETS, 'output': string('New directory for the pictures.'), 'renderer': string('Blender executable. Omit for the one GREA installed, or an installed one.'),
          'clip': string('Clip to show. Omit for the first one.'), 'timeout': integer(300, 10, 7200, description='Limit for drawing, in seconds.')},
         ['index','assets','output']), ['filesystem_read','filesystem_write','process']),
 'take_assets': (
     'Copy chosen assets with every file they refer to, and record maker and licence. Existing files with other content are never replaced.',
     obj({**_ASSETS, 'output': string('New directory, or one filled by this operation before; outside of the indexed directory.')}, ['index','assets','output']),
     ['filesystem_read','filesystem_write']),
})

ERROR_SCHEMA = obj({'code': string(), 'message':string(), 'retryable':{'type':'boolean'}, 'details':{'type':'object'}, 'next_action':string()}, ['code','message','retryable','details','next_action'])
ENVELOPE_SCHEMA = obj({
 'schema_version':{'const':1}, 'product':{'const':'grea'}, 'version':string(), 'operation':string(), 'run_id':string(),
 'status':{'enum':['ok','partial','error']}, 'result':{'type':['object','null']},
 'evidence':array({'type':'object'}), 'limitations':array({'type':'string'}), 'limits':{'type':'object'},
 'error':{'anyOf':[ERROR_SCHEMA,{'type':'null'}]},
}, ['schema_version','product','version','operation','run_id','status','result','evidence','limitations','limits','error'])

def catalog():
    return [{'name': name, 'description': description, 'inputSchema': schema,
             'outputSchema': ENVELOPE_SCHEMA, 'effects': effects,
             'annotations': {'readOnlyHint': not any(x in effects for x in ('filesystem_write','process','process_when_probe_requested')), 'destructiveHint': name=='run_tool', 'idempotentHint': name in ('session','list_tools','describe_tool','plan_workflow','inspect_target','case_status','validate_unity_project','plan_unity_project','plan_unity_generation'), 'openWorldHint':name in ('run_tool','generate_unity_project','recover_unity_generation')}}
            for name,(description,schema,effects) in CONTRACTS.items()]
