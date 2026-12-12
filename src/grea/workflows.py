"""Five-stage Skill routing with compatible workflow modes; plans are not execution."""
from .common import package_root
from . import __version__
from grea.contracts.lifecycle import metadata, check_change, CHANGE_MODES

STEPS_VERSION = 2

WORKFLOWS = {
 'recover': {'title':'完整恢复/首次重建','baseline':'同版本、同状态的原版资源与实际运行','dimensions':['rules','runtime','visual'], 'steps':[('source_runtime_evidence', '原版运行与内容取证.md',['unpack_xapk','video_manifest','video_sheet']),('unity_asset_evidence', 'Unity来源工程重建.md#资源提取与引用恢复',['assetripper','unity_dependency_audit']),('unity_code_evidence', 'Unity来源工程重建.md#可运行工程重建',['ilspy','cpp2il','il2cppdumper','ghidra']),('handoff_project_inventory', '已采用工程接续与三方合并.md#已采用工程的业务接续',['unity_asset_ledger']),('acceptance_review', '测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'静态提取可以独立继续；缺原生运行证据时不关闭动态一致性。'},
 'fix': {'title':'局部一致性修复','baseline':'相关原版依据与受影响入口','dimensions':['rules','runtime'], 'steps':[('scoped_development_review', '开发模式与实施流程.md#开发前检查与迭代',[]),('unity_ui_review', 'Unity界面还原与输入交互.md',[]),('gameplay_rule_comparison', '玩法规则与随机一致性.md',['compare_traces']),('unity_animation_review', 'Unity动画特效与事件时序.md',['compare_events']),('acceptance_review', '测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'按具体缺口选专题，不重新完整解包或无条件做性能基准。'},
 'port': {'title':'跨引擎转原生 Unity/清理源引擎残留','baseline':'原版规则语义与可观察结果；原生可维护门','dimensions':['rules','runtime','visual','native'], 'steps':[('native_conversion_mapping', '跨引擎原生转换规范.md#原生转换规范',[]),('native_behavior_comparison', '跨引擎原生转换规范.md#跨引擎移植与行为一致性',['compare_events']),('unity_ui_framework_migration', 'UnityUI框架迁移.md',[]),('gameplay_rule_comparison', '玩法规则与随机一致性.md',['compare_traces']),('acceptance_review', '测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'不在 Unity 中复刻源引擎运行时；转换器一次性运行，生产不依赖它；守卫、原版对照与原生可维护三门分别报告。'},
 'reskin': {'title':'授权换皮','baseline':'美术样板及批准设计；换皮阶段保持原布局、入口、操作和玩法','dimensions':['runtime','visual'], 'steps':[('reskin_art_review', '换皮美术与主题资源.md#游戏换皮与资源制作',['image_alpha_audit']),('unity_ui_review', 'Unity界面还原与输入交互.md',[]),('unity_animation_review', 'Unity动画特效与事件时序.md',[]),('acceptance_review', '测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'先选样定风格、成套美术/Spine生产、样板完整替换，再按用户批准全量换皮和修Bug；UI/UE调优最后进行。已有素材复用，不自动收费、安装或逐页审批。'},
 'evolve': {'title':'已恢复工程的有限二次开发','baseline':'冻结旧工程的玩法与持久化不变量；批准新设计决定允许的UI/UE维度','dimensions':['identity','rules','runtime','visual'], 'steps':[('change_contract', '变更合同与版本兼容.md#生命周期与变更合同',['theme_assets']),('reskin_art_review', '换皮美术与主题资源.md#游戏换皮与资源制作',['image_alpha_audit']),('acceptance_review', '测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'当前只覆盖UI/UE；候选设计可用于样板但不冒称批准；不扩展玩法、推送或发布。'},
 'refactor': {'title':'结构重构/UI迁移','baseline':'当前工程行为、GUID/fileID、动态加载键','dimensions':['identity','runtime'], 'steps':[('unity_project_structure', 'Unity工程规范与验收.md#工程结构与开发规范',['unity_asset_ledger']),('unity_asset_migration', 'Unity重构与资源迁移.md',['unity_dependency_audit']),('unity_ui_framework_migration', 'UnityUI框架迁移.md',[]),('acceptance_review', '测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'UI框架迁移仅在本次要求时进行；不凭未引用列表删除资产。'},
 'performance': {'title':'性能优化','baseline':'同设备、场景、输入、随机和负载的前后结果','dimensions':['performance','rules','runtime'], 'steps':[('performance_baseline_comparison', 'Unity性能分析与配置表现预检.md#性能分析与优化验证',[]),('acceptance_review', '测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'不通过改变随机、限帧或画质制造收益；不冒称已验证目标渠道。'},
 'deliver': {'title':'构建/预览/发布','baseline':'源码/资产/构建ID与目标平台','dimensions':['identity','platform'], 'steps':[('release_contract', '游戏构建与版本发布.md',['verify_payload_tree']),('acceptance_review', '测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'默认Mac；只进入本次已授权的预览、安装或发布环节。'},
 'maintain': {'title':'工具/技能/复盘维护','baseline':'调用契约、文档、兼容入口与必要测试','dimensions':['identity'], 'steps':[('tool_contract_review', '工具调用与证据契约.md#模块与工具的选择',['check_grea_skill']),('retrospective_review', '复盘规范与工具晋升.md#开发复盘与规范更新',[])], 'boundary':'不启动无关游戏、收费服务或Git推送。'},
}

for _mode in ('feature','tuning','prototype','operate'):
    WORKFLOWS[_mode]=dict(title=_mode,baseline='Explicit old invariants and approved objective; operations remain read-only',dimensions=['identity'] if _mode=='operate' else ['identity','rules','runtime','visual'],steps=[('change_contract', '变更合同与版本兼容.md#生命周期与变更合同',[])],boundary='Plan/contract does not authorize writes or claim runtime success.')

HANDOFF = '恢复流程与初版交接.md#全量初版工程与协作'
SOURCE_EVIDENCE = '原版运行与内容取证.md'
ACCEPTANCE = '测试验收与结果交付.md#验收分层与结果交付'
RELEASE = '游戏构建与版本发布.md'
REFACTOR = 'Unity重构与资源迁移.md#整体重构工作流'
PACKAGE_ACTIONS = {
    'apk': ('unpack-xapk', 'unpack_xapk'),
    'xapk': ('unpack-xapk', 'unpack_xapk'),
    'wxapkg': ('unpack-wxapkg', 'wxapkg-unpack'),
}

SOURCE_MAPPINGS = {'cocos': 'Cocos到Unity映射.md'}
SOURCE_ENGINES = ('unknown', 'unity', 'cocos', 'laya', 'other')
RESKIN_SEQUENCE = [
    ('style_sample', 'Select real functional interfaces, one representative character and representative monsters; create a coherent visible style.'),
    ('art_production', 'Produce UI/icon slices, character/monster source art, core effects, and required character/monster/effect Spine exports.'),
    ('sample_replace', 'Replace 100% of the selected art and effects while preserving original layout, operations and functionality.'),
    ('full_reskin', 'After user approval of the visible sample style, replace all scoped art and fix affected bugs.'),
    ('game_tuning', 'Only after full reskin and bug fixes, apply the separately scoped UI/UX tuning budget.'),
]
for intent in ('assess', 'evidence', 'research'):
    WORKFLOWS[intent] = {
        'title': '只读成本评估' if intent == 'assess' else '来源取证',
        'baseline': '显式来源身份、已观察行为与未知范围',
        'dimensions': ['identity'],
        'steps': [('source_runtime_evidence', '原版运行与内容取证.md', ['video_manifest', 'video_sheet'])],
        'boundary': '不进入游戏实现；提取不证明服务器或完整玩法。',
    }

SKILL_ROUTES = {
    'research': ('grea-research', 'research'),
    'assess': ('grea-research', 'research'),
    'evidence': ('grea-recover', 'recover'),
    'recover': ('grea-recover', 'recover'),
    'port': ('grea-recover', 'recover'),
    'fix': ('grea-develop', 'develop'),
    'refactor': ('grea-develop', 'develop'),
    'performance': ('grea-develop', 'develop'),
    'reskin': ('grea-develop', 'develop'),
    'evolve': ('grea-develop', 'develop'),
    'feature': ('grea-develop', 'develop'),
    'tuning': ('grea-develop', 'develop'),
    'prototype': ('grea-develop', 'develop'),
    'operate': ('grea-develop', 'develop'),
    'deliver': ('grea-release', 'release'),
    'maintain': ('grea', 'orchestration'),
}


def add_skill_route(result, mode):
    skill, stage = SKILL_ROUTES[mode]
    result.update(primary_skill=skill, stage=stage, entrypoint=skill + '/SKILL.md')
    return result


def reference(name):
    """Resolve a step name (file, optionally with a #section anchor) to its reference file."""
    name = name.partition('#')[0]
    plugin = package_root() / 'plugin'
    found = sorted(path for path in [plugin / 'shared' / name, *(plugin / 'skills').glob('*/references/' + name)] if path.is_file())
    if len(found) != 1:
        raise KeyError('reference not uniquely resolvable: ' + name)
    return found[0]


def section(name):
    """Section anchor inside a consolidated reference, when the step names one."""
    return {'section': name.partition('#')[2]} if '#' in name else {}


def required_dimensions(mode, source_engine='unknown', target_engine='unity', backend='none'):
    if mode == 'deliver':
        dimensions=list(WORKFLOWS[mode]['dimensions'])
    elif source_engine == 'unknown' and mode in ('recover', 'port') and target_engine=='unity':
        dimensions=['identity']
    elif target_engine=='none':dimensions=['identity']
    else:dimensions=list(WORKFLOWS[mode]['dimensions'])
    if target_engine=='unity' and source_engine in ('cocos','laya','other') and mode in ('recover','port','fix','refactor','performance','reskin','evolve','feature','tuning','prototype') and 'native' not in dimensions:
        dimensions.append('native')
    if target_engine!='unity':dimensions=[x for x in dimensions if x!='native']
    if backend=='go' and mode not in ('assess','evidence','research','maintain'):
        dimensions=list(dict.fromkeys(dimensions+['identity','rules','runtime']))
    return dimensions


def readiness(materials, evidence, *, commands_when_ready=()):
    # Workflow inputs describe intent. They do not supply or verify the actual materials.
    return dict(preconditions=list(materials), missing_materials=list(materials), ready=not materials,
                expected_evidence=list(evidence), commands_when_ready=list(commands_when_ready))


def workflow_step(step_id, name, phase, materials, evidence, *, command=None, commands_when_ready=(), tool_ids=(),
                  **details):
    step = dict(id=step_id, reference=str(reference(name)), **section(name), tool_ids=list(tool_ids),
                phase=phase, executed=False, grea_operations=[], **details,
                **readiness(materials, evidence, commands_when_ready=commands_when_ready))
    if command:
        step.update(command=f'grea {command}', execution_provider='GREA')
        module = command.split()[0]
        if module not in step['tool_ids']:
            step['tool_ids'].insert(0, module)
    elif commands_when_ready:
        step['execution_provider'] = 'GREA'
    return step


def source_preflight(source_format, source_engine, *, recovery=False, extract=True):
    steps = [workflow_step('source_inventory', HANDOFF if recovery else SOURCE_EVIDENCE, 'source_evidence',
                           ('source_path',), ('source_digest_and_inventory',),
                           command='research inspect-target', kind='source_inventory')]
    if source_format in PACKAGE_ACTIONS:
        action, tool = PACKAGE_ACTIONS[source_format]
        dependencies = [tool]
        if source_engine == 'unity' and recovery:
            dependencies.append('assetripper')
        steps.append(workflow_step(
            'source_dependencies', SOURCE_EVIDENCE, 'source_evidence',
            ('container_identity', 'source_scope'), ('dependency_inventory',),
            command='system doctor', kind='source_dependencies', dependency_tool_ids=dependencies,
            dependency_check='Confirm container type, split packages, and approved scope. Pass the selected '
                             'dependency IDs to doctor and leave probing disabled for the presence check.',
        ))
        if extract:
            steps.append(workflow_step(
                'source_extraction', SOURCE_EVIDENCE, 'source_evidence',
                ('container_identity', 'source_scope', 'dependency_inventory', 'isolated_output'),
                ('extraction_manifest_and_unresolved_entries',), kind='source_extraction',
                commands_when_ready=(f'grea source {action}',), tool_ids=(tool, 'source'),
            ))
    return steps


def platform_family(target_platform):
    if not target_platform:
        return None
    name = target_platform.strip().lower().replace('/', '-').replace('_', '-')
    system = name.split('-')[0]
    if system in ('macos', 'darwin', 'osx', 'standaloneosx', 'mac', 'macosx'):
        return 'macos'
    if system in ('windows', 'standalonewindows', 'standalonewindows64', 'win', 'win32', 'win64'):
        return 'windows'
    return name or None


def player_step(target_platform, target_engine, *, step_id='player_run'):
    family = platform_family(target_platform)
    materials = ('target_build_identity', 'isolated_run_scenario', 'run_authority')
    details = dict(kind='run', run_status='not_run', target_platform=target_platform,
                   applies_when='An existing build matches the project inputs, target, and scoped test route.')
    if target_engine == 'unity' and family == 'macos':
        return workflow_step(step_id, ACCEPTANCE, 'verification',
                             (*materials, 'artifact_manifest_and_sha256', 'macos_run_host',
                                                'isolated_output'),
                             ('player_run_receipt', 'scoped_runtime_evidence'), **details,
                             commands_when_ready=('grea qa player-run',), tool_ids=('qa',), host_platform='Darwin',
                             run_boundary='The manifest-bound runner records a launch. Collect the scoped business evidence separately.')
    guide = ('测试验收与结果交付.md#跨平台构建与单文件交付' if family == 'windows' else ACCEPTANCE)
    platform_input = 'target_platform' if family is None else 'project_runner_for_target_platform'
    return workflow_step(step_id, guide, 'verification', (*materials, platform_input), ('scoped_runtime_evidence',),
                         **details)


def go_delivery_steps():
    guide = RELEASE + '#非Unity目标交付'
    return [
        workflow_step('server_build', guide, 'verification',
                      ('go_project_and_main_package', 'locked_go_toolchain', 'isolated_output', 'build_authority'),
                      ('target_build_identity', 'binary_and_dependency_hashes'), kind='build',
                      command='server inspect', commands_when_ready=('grea server build-local',),
                      applies_when='An approved host build is needed; take the target bundle path for cross-builds.'),
        workflow_step('server_run', guide, 'verification',
                      ('target_build_identity', 'project_server_run_entrypoint', 'isolated_server_config_and_dependencies',
                       'request_scenario', 'run_authority'),
                      ('request_trace', 'persistence_and_idempotence_evidence'), kind='run', run_status='not_run',
                      applies_when='Launch the selected binary or image using the project entrypoint in an isolated '
                                   'environment. Record the scoped requests and bind the trace to that build identity.'),
        workflow_step('server_materialize', guide, 'verification',
                      ('go_project_and_main_package', 'locked_go_toolchain', 'local_profile_bundle_inputs',
                       'goos_goarch', 'isolated_output', 'package_authority'),
                      ('target_server_bundle_and_manifest',), kind='materialize', tool_ids=('server',),
                      commands_when_ready=('grea server local-bundle',),
                      applies_when='A local-profile bundle is needed; use the project build path for container images.'),
        workflow_step('server_verify', guide, 'verification', ('local_http_fixture_manifest', 'request_trace'),
                      ('fixture_trace_verdict',), kind='verify', command='server verify-local-run',
                      applies_when='The project ran a supported local HTTP fixture. Also review bundle hashes and '
                                   'the project runtime evidence against the target server identity.'),
    ]


def delivery_steps(target_engine, backend, target_platform):
    guide = RELEASE + '#构建执行契约'
    promotion_guide = RELEASE + '#清单与current晋升'
    joint_delivery = target_engine == 'unity' and backend == 'go'
    promotion_inputs = ('verified_release_manifest', 'scoped_runtime_evidence', 'promotion_authority')
    if joint_delivery:
        promotion_inputs += ('verified_client_server_pair',)
    promote = workflow_step('promote_release', promotion_guide, 'verification', promotion_inputs,
                            ('reviewed_current_manifest_and_rollback_record',), kind='promote')
    if target_engine == 'none' and backend == 'go':
        return [*go_delivery_steps(), promote]
    build_inputs = ('project_source_and_assets_identity', 'target_build_spec_and_toolchain',
                    'isolated_output', 'build_authority')
    if target_engine != 'unity':
        guide = RELEASE + '#非Unity目标交付'
    if target_engine == 'cocos':
        build_inputs += ('existing_cocos_replay_contract',)
    payload = RELEASE + '#运行载荷与精简构建'
    steps = [
        workflow_step('client_build', guide, 'verification', build_inputs,
                      ('target_build_identity', 'native_build_report_and_logs'),
                      kind='build', applies_when='No suitable build exists for the approved target and input identity.'),
        player_step(target_platform or ('macOS' if target_engine == 'unity' else None), target_engine),
        workflow_step('payload_materialize', payload, 'verification',
                      ('reviewed_payload_plan_and_sha256', 'isolated_output', 'package_authority'),
                      ('materialized_payload_and_file_manifest',), kind='materialize', tool_ids=('build',),
                      commands_when_ready=('grea build payload-apply',),
                      applies_when='A new payload is needed. An existing payload goes straight to verification.',
                      preparation=workflow_step(
                          'payload_plan', payload, 'verification', ('target_build_identity', 'input_payload_root_and_manifest',
                                                    'independent_payload_target', 'isolated_output', 'package_authority'),
                          ('payload_plan_for_review',), tool_ids=('build',),
                          commands_when_ready=('grea build payload-plan',),
                          applies_when='The payload needs materialization and has no reviewed plan yet.',
                      )),
        workflow_step('payload_verify', guide, 'verification', ('existing_payload_root', 'matching_payload_manifest'),
                      ('payload_file_hash_verdict',), kind='verify', command='build payload-verify',
                      applies_when='A payload exists for this target, including an already materialized payload.'),
    ]
    if joint_delivery:
        steps.extend(dict(step, kind=step['id']) for step in go_delivery_steps())
        steps.append(workflow_step(
            'verify_client_server_pair', promotion_guide, 'verification',
            ('client_build_identity', 'client_payload_verification', 'server_build_identity',
             'server_artifact_and_runtime_verification', 'client_server_protocol_and_config_versions',
             'joint_runtime_evidence'),
            ('verified_client_server_pair',), kind='verify_client_server_pair',
            applies_when='Bind the client and Go server versions and artifact hashes to the same intended release. '
                         'Verify protocol and config compatibility and a representative joint runtime scenario.',
        ))
    return [*steps, promote]


def refactor_stages(target_platform):
    run = player_step(target_platform, 'unity', step_id='refactor_player_smoke')
    return [
        dict(id='whole_project_refactor', stage='whole_project_refactor',
             commands=['grea project inspect', 'grea code inspect'],
             **readiness(('project_path_and_state', 'refactor_scope', 'frozen_baseline'),
                         ('assembly_dependencies', 'affected_consumer_inventory')),
             followups=[
                 workflow_step('creator_registration_layout', REFACTOR, 'implementation',
                               ('source_registration_assembly', 'families_mapping',
                                                            'isolated_output'), ('compatibility_layout_and_method_map',),
                               tool_ids=('code',), commands_when_ready=('grea code csharp-registration-layout',),
                               applies_when='The adopted project has a scoped Creator registration assembly.'),
                 workflow_step('native_move_plan', REFACTOR, 'implementation',
                               ('refactor_scope', 'frozen_baseline', 'native_move_requests',
                                                            'isolated_output'), ('native_move_plan_for_review',),
                               tool_ids=('project',), commands_when_ready=('grea project unity-plan',)),
                 workflow_step('native_move_apply', REFACTOR, 'implementation',
                               ('reviewed_native_plan_and_sha256', 'matching_editor',
                                                            'implementation_authority', 'isolated_output'),
                               ('native_identity_readback',), tool_ids=('project',),
                               commands_when_ready=('grea project unity-apply',)),
             ],
             evidence='Select local changes or whole-project rewrite from the adopted project and frozen scope.',
             executed=False),
        dict(run, stage='player_smoke_and_repairs', commands=[],
             evidence='The same target build reaches the scoped business result from the ordinary entry.'),
        dict(id='promote_reusable_tools', stage='promote_reusable_tools', commands=['grea workflow plan-workflow'],
             **readiness(('verified_reusable_consumer_evidence',), ('tool_contract_and_consumer_proof',)),
             evidence='Isolated tool contract, consumer proof, and reusable workflow instructions.', executed=False),
        dict(id='retire_intermediate_inputs', stage='retire_intermediate_inputs',
             commands=['grea project unity-inspect-move'],
             **readiness(('verified_native_replacements', 'consumer_inventory', 'rollback_record',
                          'isolated_output', 'implementation_authority'),
                         ('retirement_record_and_rebuilt_target_evidence',),
                         commands_when_ready=('grea asset collect-recovered-layout',
                                              'grea asset stage-native-references')),
             evidence='Native replacements and verified object pointers, dynamic-load review, '
                      'reversible retirement, and rebuilt target verification.', executed=False),
    ]


def initial_project_pipeline(result, mode):
    result['required_providers']=[]
    result['toolchain']=dict(product='GREA', recovery_command='grea source convert', development_command='grea project inspect',
                             runtime='not_checked', check_tool='toolchain_check', missing_or_incompatible='needs_action',
                             recovery_owner='GREA', engineering_owner='GREA', workflow_owner='GREA',
                             force_reexport_existing_project=False)
    if mode not in ('recover','port'):return result
    result['initial_project_pipeline']=dict(export_owner='GREA', recovery_command='grea source convert',
        engineering_owner='GREA', development_command='grea project adopt-plan', execution_tool='source',
        business_owner='game_agent_after_handoff', handoff_audit='manifest_bytes_then_explicit_native_contract',
        grea_role='research_recovery_and_development', all_scope_export='supported_source_profiles',
        provider_version=__version__, executed=False,
        stages=['check_capabilities','freeze_inputs_and_plan','bulk_export','audit_project_bytes',
                'project_adoption_and_native_verification','business_continuation'],
        business_continuation_route=dict(primary_skill='grea-develop',stage='develop',entrypoint='grea-develop/SKILL.md'))
    for step in result['steps']:
        step['business_development_requires_verified_bulk_handoff'] = step['phase'] not in ('research', 'source_evidence')
    result['limitations'].append('Research/evidence may precede export. Full initial-project handoff is required before business development; lookup/IR/media or completed flags do not satisfy it. Legacy converter IDs remain callable, not the primary bulk pipeline.')
    return result



def recovery_steps(stages, source_engine, source_format, target_engine):
    steps = source_preflight(source_format, source_engine, recovery=True)
    evidence = [s for s in stages if s['phase'] == 'source_evidence']
    remaining = [s for s in stages if s['phase'] != 'source_evidence']
    steps.extend(evidence)
    if source_engine != 'unknown' and target_engine == 'unity':
        requirements = ('source_inventory', 'supported_source_profile', 'source_scope', 'dependency_inventory',
                        'reviewed_conversion_plan', 'isolated_output', 'conversion_authority')
        if source_format in PACKAGE_ACTIONS:
            requirements += ('extraction_manifest_and_unresolved_entries',)
        if source_format == 'il2cpp':
            requirements += ('il2cpp_code_evidence_and_gaps',)
        steps.append(workflow_step('source_conversion', HANDOFF, 'freeze_then_bulk_export_then_handoff', requirements,
                                   ('independent_candidate_and_handoff_manifest',), kind='source_conversion',
                                   tool_ids=('source',), commands_when_ready=('grea source convert',),
                                   bulk_export_status='requires_source_identity_and_explicit_plan'))
    steps.extend(remaining)
    return steps


def reference_steps(mode, source_engine, source_format):
    value = WORKFLOWS[mode]
    unknown = source_engine == 'unknown' and mode in ('recover', 'port')
    names = WORKFLOWS['evidence']['steps'] if unknown else value['steps']
    if mode == 'port' and source_engine == 'unity':
        names = [*WORKFLOWS['recover']['steps'][:3], *names]
    steps = []
    for step_id, name, tools in names:
        if step_id == 'source_runtime_evidence':
            step = workflow_step(step_id, name, 'source_evidence', ('scoped_runtime_media', 'isolated_output'),
                                 ('original_observations_and_media_index',), tool_ids=('video_manifest', 'video_sheet'))
        elif step_id == 'unity_asset_evidence':
            tools = {'unity': ('assetripper',), 'cocos': ('cocos_assets', 'cocos_modules')}.get(source_engine, ())
            step = workflow_step(step_id, name, 'source_evidence',
                                 ('frozen_inputs', 'dependency_inventory', 'isolated_output'),
                                 ('asset_identity_and_reference_evidence',), tool_ids=tools)
        elif step_id == 'unity_code_evidence':
            if source_engine != 'unity':
                continue
            if source_format == 'il2cpp':
                step = workflow_step(step_id, name, 'source_evidence',
                                     ('il2cpp_binary_and_metadata', 'dependency_inventory', 'isolated_output'),
                                     ('il2cpp_code_evidence_and_gaps',), tool_ids=('cpp2il', 'il2cppdumper', 'ghidra'))
            elif source_format == 'mono':
                step = workflow_step(step_id, name, 'source_evidence', ('managed_assemblies', 'isolated_output'),
                                     ('managed_code_evidence_and_gaps',), tool_ids=('ilspy',))
            else:
                step = workflow_step(step_id, name, 'source_evidence', ('unity_scripting_backend',),
                                     ('matching_code_evidence_route',))
        elif step_id == 'handoff_project_inventory':
            step = workflow_step(step_id, name, 'implementation',
                                 ('candidate_or_adopted_project_path', 'handoff_manifest'),
                                 ('project_and_handoff_inventory',), command='project inspect', tool_ids=tools)
        else:
            phase = 'implementation' if step_id == 'unity_ui_framework_migration' else 'verification'
            if step_id == 'native_conversion_mapping':
                phase = 'source_evidence'
            step = workflow_step(step_id, name, phase, ('scoped_baseline_and_inputs', 'isolated_output'),
                                 ('scoped_change_or_comparison_evidence',), tool_ids=tools)
        steps.append(step)
    if source_engine in ('cocos', 'laya', 'other') and mode in ('recover', 'fix'):
        steps[:0] = [
            workflow_step('native_conversion_mapping', '跨引擎原生转换规范.md#原生转换规范',
                          'source_evidence' if mode == 'recover' else 'implementation',
                          ('source_mapping', 'approved_native_scope'), ('native_mapping_plan',)),
            workflow_step('native_behavior_comparison', '跨引擎原生转换规范.md#跨引擎移植与行为一致性', 'implementation',
                          ('source_runtime_baseline', 'native_candidate'), ('behavior_comparison',),
                          tool_ids=('laya_contract_audit',) if source_engine == 'laya' else ()),
        ]
    if source_engine in SOURCE_MAPPINGS and mode in ('recover', 'fix', 'port'):
        phase = 'implementation' if mode == 'fix' else 'source_evidence'
        steps.insert(1, workflow_step('cocos_source_mapping', SOURCE_MAPPINGS[source_engine], phase,
                                     ('source_profile_and_mapping_scope',), ('cocos_to_unity_mapping',)))
    preferred = {'unity_asset_ledger': 'snapshot_unity_assets', 'unity_dependency_audit': 'audit_unity_dependencies',
                 'compare_traces': 'compare_gameplay_traces', 'audit_numeric_texture': 'inspect_numeric_texture'}
    for step in steps:
        step['grea_operations'] = [preferred[t] for t in step['tool_ids'] if t in preferred]
    return steps


def explicit_target_steps(mode, target_engine, backend):
    steps = []
    if mode in ('assess', 'research'):
        return [workflow_step('research_assessment', '调研流程与成本判断.md', 'research',
                              ('scoped_research_evidence', 'isolated_output'),
                              ('research_report',), tool_ids=('research_report',))]
    if target_engine == 'cocos':
        steps.append(workflow_step('legacy_target_compatibility',
                                   'Cocos存量工程与目标工具.md#存量工程与迁移边界', 'implementation',
                                   ('existing_cocos_project_or_historical_contract', 'creator_version'),
                                   ('compatibility_scope_and_known_gaps',), kind='legacy_target_compatibility',
                                   tool_ids=('cocos_project',) if mode in ('recover', 'port') else ()))
    if backend == 'go':
        steps.append(workflow_step('server_inventory', 'Go服务端六服框架.md#六服职责与事务', 'implementation',
                                   ('go_project_path',),
                                   ('go_project_and_server_scope',), command='server inspect'))
    if mode in ('feature', 'tuning', 'prototype', 'operate'):
        steps.append(workflow_step('change_contract', '变更合同与版本兼容.md#生命周期与变更合同', 'implementation',
                                   ('approved_scope_and_baseline',), ('change_or_operations_contract',)))
    return steps

def plan(mode, source_engine='unknown', engine_version=None, source_format=None,
         target_platform=None, acceptance_profile='scoped', change_contract=None, target_engine='unity',
         backend='none', lifecycle_stage=None, work_mode=None, delivery_level=None, legacy_steps=False):
    meta=metadata(mode,lifecycle_stage,work_mode,delivery_level)
    check_change(mode,change_contract,meta)
    if change_contract is not None and mode not in CHANGE_MODES:
        from .common import GreaError
        raise GreaError('INVALID_CHANGE_CONTRACT','Change contracts apply only to explicit change workflows.')
    if change_contract is not None:
        from grea.contracts.change import validate
        change_contract=validate(change_contract)
    if target_engine=='none' and backend=='none' and mode in ('feature','tuning','prototype'):
        from .common import GreaError
        raise GreaError('TARGET_REQUIRED','Select an implementation target for a change workflow.')
    value = WORKFLOWS[mode]
    format_key = source_format.strip().lower() if source_format else None
    unknown = source_engine == 'unknown' and mode in ('recover', 'port')
    explicit = (target_engine != 'unity' or mode == 'research') and mode not in ('deliver', 'evidence')
    if mode == 'deliver':
        stages = delivery_steps(target_engine, backend, target_platform)
    elif explicit:
        stages = explicit_target_steps(mode, target_engine, backend)
        if not stages:
            from .common import GreaError
            raise GreaError('TARGET_REQUIRED','Choose a client target or Go backend for implementation.')
    else:
        stages = reference_steps(mode, source_engine, format_key)
    if mode in ('recover', 'port'):
        stages = recovery_steps(stages, source_engine, format_key, target_engine)
    elif mode in ('evidence', 'assess') and not explicit:
        stages = source_preflight(format_key, source_engine, extract=mode == 'evidence') + stages
        if mode == 'evidence' and legacy_steps:
            # Restore the old extraction-first presentation without changing its readiness or commands.
            stages.sort(key=lambda step: step['id'] != 'source_extraction')
    if mode == 'refactor' and target_engine == 'unity':
        stages[:0] = [
            workflow_step('project_inventory', REFACTOR, 'verification', ('project_path',), ('project_state_and_identity',),
                          kind='project_inventory', command='project inspect'),
            workflow_step('refactor_scope', REFACTOR, 'verification',
                          ('project_state_and_identity', 'refactor_scope', 'frozen_baseline'),
                          ('selected_local_or_whole_project_route',), kind='refactor_scope'),
        ]
    if target_engine == 'unity' and mode in ('recover', 'port', 'fix', 'refactor', 'performance', 'reskin', 'evolve'):
        stages = [player_step(target_platform, target_engine) if step['id'] == 'acceptance_review' else step
                  for step in stages]
    if backend == 'go' and not explicit and mode not in ('deliver', 'assess', 'research', 'evidence'):
        stages.extend(explicit_target_steps(mode, 'none', backend)[:1])
    next_decision = 'select_supported_format_and_scope'
    if unknown:
        next_decision = 'identify_source_engine'
    elif explicit and mode in ('research', 'assess'):
        next_decision = 'review_research_decision'
    elif not explicit and mode in ('evolve', 'feature', 'tuning', 'prototype') and change_contract is None:
        next_decision = 'define_change_contract'
    result=add_skill_route(dict(mode=mode, title='Research and explicitly selected target' if explicit else value['title'],
                required_dimensions=required_dimensions(mode, source_engine,target_engine,backend), steps=stages,
                stepsVersion=STEPS_VERSION,
                executed=False, next_decision=next_decision,
                task=dict(intent=mode, source_engine=source_engine, engine_version=engine_version,
                          source_format=source_format, target_platform=target_platform,
                          acceptance_profile=acceptance_profile, change_contract=change_contract,**meta),
                limitations=['Source identity is caller-declared; parser support must be checked against its adapter catalog.']),mode)
    if explicit:
        result['limitations'] = ['Plan and research recommendation do not authorize game development. '
                                 'Creator/Go tools have finite support; live runtime acceptance is separate.']
    else:
        result.update(baseline=value['baseline'], boundary=value['boundary'], source_engine=source_engine)
    if target_engine == 'cocos':
        result['target_scope'] = 'existing_cocos_targets_only'
        result['limitations'].append('Explicit Cocos/Creator targets are supported for existing compatibility and historical replay only.')
    if mode in ('reskin','evolve') and (not change_contract or change_contract['schema_version']==1):
        result['reskin_sequence']=[dict(id=stage,stage=stage,outcome=outcome,executed=False)
                                   for stage,outcome in RESKIN_SEQUENCE]
        result['art_production']=(change_contract or {}).get('art_production')
        result['limitations'].append('The art sequence applies to a reskin-led task; an existing prototype is not style approval. Stage and completion references are caller declarations, not executed acceptance.')
    if mode == 'refactor' and target_engine == 'unity':
        result['refactor_workflow'] = dict(reference=str(reference(REFACTOR)), **section(REFACTOR),
                                          stages=refactor_stages(target_platform), executed=False)
    if change_contract and change_contract['schema_version']==2:
        result['baseline']='Explicit old invariants plus declared approved increment and compatibility contract'
        result['boundary']='Contract/plan only; new business implementation, actual user authority and affected runtime evidence remain separate.'
    if target_engine == 'unity' and mode in ('recover', 'port', 'fix', 'feature', 'refactor', 'reskin', 'evolve', 'deliver'):
        guide = '测试验收与结果交付.md#开发与UI对照'
        result['visual_review'] = {
            'applies_when': 'Reproducing or changing an existing player-visible screen, scene, or feedback.',
            'reference': str(reference(guide)), **section(guide),
            'before_implementation': 'Locate original runtime media in project evidence, user archives, recordings and historical handoffs. Identify the version, state and viewport.',
            'source_media': 'Ask the user for original gameplay recordings or screenshots. Reuse supplied media, archive originals with hashes, and index observed feature states by timecode and saved keyframe or original screenshot.',
            'prefab_evidence': 'Trace the original window and item prefabs through the running UI. Record active, hidden, replaced and generated nodes.',
            'logic_evidence': 'Map original controller functions and event timing to adopted code or an explicit port. Record unsupported behavior and intentional differences.',
            'candidate_evidence': 'Compare the target Player at the corresponding state. Use timed frames or a clip for transitions, combat and animation.',
            'baseline_exception': 'Record the approved design or existing customized behavior and its precise scope.',
            'verdicts': ['functional', 'visual', 'overall'],
            'executed': False,
        }
    result['task'].update(meta)
    result.update(target_engine=target_engine,backend=backend)
    result['task'].update(target_engine=target_engine,backend=backend)
    result['limitations'].append('The workflow request declares intent, target, and scope metadata. '
                                 'Supply and verify the listed materials before executing any step. '
                                 'Tool IDs identify dependencies and candidates, and commands_when_ready are conditional.')
    return initial_project_pipeline(result,mode)
