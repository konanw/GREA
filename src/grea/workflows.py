"""Five-stage Skill routing with compatible workflow modes; plans are not execution."""
from pathlib import Path
from .common import package_root
from . import __version__
from grea.contracts.lifecycle import metadata, check_change, CHANGE_MODES

WORKFLOWS = {
 'recover': {'title':'完整恢复/首次重建','baseline':'同版本、同状态的原版资源与实际运行','dimensions':['rules','runtime','visual'], 'steps':[('原版运行与内容取证.md',['unpack_xapk','video_manifest','video_sheet']),('Unity来源工程重建.md#资源提取与引用恢复',['assetripper','unity_dependency_audit']),('Unity来源工程重建.md#可运行工程重建',['ilspy','cpp2il','il2cppdumper','ghidra']),('已采用工程接续与三方合并.md#已采用工程的业务接续',['unity_asset_ledger']),('测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'静态提取可以独立继续；缺原生运行证据时不关闭动态一致性。'},
 'fix': {'title':'局部一致性修复','baseline':'相关原版依据与受影响入口','dimensions':['rules','runtime'], 'steps':[('开发模式与实施流程.md#开发前检查与迭代',[]),('Unity界面还原与输入交互.md',[]),('玩法规则与随机一致性.md',['compare_traces']),('Unity动画特效与事件时序.md',['compare_events']),('测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'按具体缺口选专题，不重新完整解包或无条件做性能基准。'},
 'port': {'title':'跨引擎转原生 Unity/清理源引擎残留','baseline':'原版规则语义与可观察结果；原生可维护门','dimensions':['rules','runtime','visual','native'], 'steps':[('跨引擎原生转换规范.md#原生转换规范',[]),('跨引擎原生转换规范.md#跨引擎移植与行为一致性',['compare_events']),('UnityUI框架迁移.md',[]),('玩法规则与随机一致性.md',['compare_traces']),('测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'不在 Unity 中复刻源引擎运行时；转换器一次性运行，生产不依赖它；守卫、原版对照与原生可维护三门分别报告。'},
 'reskin': {'title':'授权换皮','baseline':'美术样板及批准设计；换皮阶段保持原布局、入口、操作和玩法','dimensions':['runtime','visual'], 'steps':[('换皮美术与主题资源.md#游戏换皮与资源制作',['image_alpha_audit']),('Unity界面还原与输入交互.md',[]),('Unity动画特效与事件时序.md',[]),('测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'先选样定风格、成套美术/Spine生产、样板完整替换，再按用户批准全量换皮和修Bug；UI/UE调优最后进行。已有素材复用，不自动收费、安装或逐页审批。'},
 'evolve': {'title':'已恢复工程的有限二次开发','baseline':'冻结旧工程的玩法与持久化不变量；批准新设计决定允许的UI/UE维度','dimensions':['identity','rules','runtime','visual'], 'steps':[('变更合同与版本兼容.md#生命周期与变更合同',['theme_assets']),('换皮美术与主题资源.md#游戏换皮与资源制作',['image_alpha_audit']),('测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'当前只覆盖UI/UE；候选设计可用于样板但不冒称批准；不扩展玩法、推送或发布。'},
 'refactor': {'title':'结构重构/UI迁移','baseline':'当前工程行为、GUID/fileID、动态加载键','dimensions':['identity','runtime'], 'steps':[('Unity工程规范与验收.md#工程结构与开发规范',['unity_asset_ledger']),('Unity重构与资源迁移.md',['unity_dependency_audit']),('UnityUI框架迁移.md',[]),('测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'UI框架迁移仅在本次要求时进行；不凭未引用列表删除资产。'},
 'performance': {'title':'性能优化','baseline':'同设备、场景、输入、随机和负载的前后结果','dimensions':['performance','rules','runtime'], 'steps':[('Unity性能分析与配置表现预检.md#性能分析与优化验证',[]),('测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'不通过改变随机、限帧或画质制造收益；不冒称已验证目标渠道。'},
 'deliver': {'title':'构建/预览/发布','baseline':'源码/资产/构建ID与目标平台','dimensions':['identity','platform'], 'steps':[('游戏构建与版本发布.md',['verify_payload_tree']),('测试验收与结果交付.md#验收分层与结果交付',[])], 'boundary':'默认Mac；只进入本次已授权的预览、安装或发布环节。'},
 'maintain': {'title':'工具/技能/复盘维护','baseline':'调用契约、文档、兼容入口与必要测试','dimensions':['identity'], 'steps':[('工具调用与证据契约.md#模块与工具的选择',['check_grea_skill']),('复盘规范与工具晋升.md#开发复盘与规范更新',[])], 'boundary':'不启动无关游戏、收费服务或Git推送。'},
}

for _mode in ('feature','tuning','prototype','operate'):
    WORKFLOWS[_mode]=dict(title=_mode,baseline='Explicit old invariants and approved objective; operations remain read-only',dimensions=['identity'] if _mode=='operate' else ['identity','rules','runtime','visual'],steps=[('变更合同与版本兼容.md#生命周期与变更合同',[])],boundary='Plan/contract does not authorize writes or claim runtime success.')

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
        'steps': [('原版运行与内容取证.md', ['video_manifest', 'video_sheet'])],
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


def step_name(step):
    """Reference file name plus section anchor, the identity a workflow step is compared by."""
    return Path(step['reference']).name + ('#' + step['section'] if step.get('section') else '')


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


def initial_project_pipeline(result, mode):
    result['required_providers']=[]
    result['toolchain']=dict(product='GREA', recovery_command='grea source convert', development_command='grea project inspect',
                             runtime='not_checked', check_tool='toolchain_check', missing_or_incompatible='needs_action',
                             recovery_owner='GREA', engineering_owner='GREA', workflow_owner='GREA',
                             force_reexport_existing_project=False)
    for step in result['steps']:
        if step.get('phase') not in ('implementation','verification') or mode in ('research','assess','evidence','maintain'):
            continue
        source_conversion=step_name(step) in {'Unity来源工程重建.md#可运行工程重建','跨引擎原生转换规范.md#原生转换规范','跨引擎原生转换规范.md#跨引擎移植与行为一致性','Cocos到Unity映射.md'}
        if mode in ('recover', 'port') and source_conversion:
            action = 'source convert'
        elif step_name(step) == 'Go服务端六服框架.md#六服职责与事务':
            action = 'server inspect'
        elif mode == 'deliver':
            action = 'build payload-plan'
        elif step.get('phase') == 'verification':
            action = 'qa player-run'
        else:
            action = 'project inspect'
        step.update(execution_provider='GREA', command='grea '+action, tool_ids=[action.split()[0]])
    if mode not in ('recover','port'):return result
    result['initial_project_pipeline']=dict(export_owner='GREA', recovery_command='grea source convert',
        engineering_owner='GREA', development_command='grea project adopt-plan', execution_tool='source',
        business_owner='game_agent_after_handoff', handoff_audit='manifest_bytes_then_explicit_native_contract',
        grea_role='research_recovery_and_development', all_scope_export='supported_source_profiles',
        provider_version=__version__, executed=False,
        stages=['check_capabilities','freeze_inputs_and_plan','bulk_export','audit_project_bytes',
                'project_adoption_and_native_verification','business_continuation'],
        business_continuation_route=dict(primary_skill='grea-develop',stage='develop',entrypoint='grea-develop/SKILL.md'))
    result['steps'].insert(0,dict(reference=str(reference('恢复流程与初版交接.md#全量初版工程与协作')),**section('恢复流程与初版交接.md#全量初版工程与协作'),tool_ids=['source'],command='grea source convert',
        phase='freeze_then_bulk_export_then_handoff',executed=False,grea_operations=[],bulk_export_status='requires_source_identity_and_explicit_plan'))
    for step in result['steps'][1:]:
        step['business_development_requires_verified_bulk_handoff']=step.get('phase') not in ('research','source_evidence')
        if 'cocos_convert' in step['tool_ids']:step['tool_ids'].remove('cocos_convert')
    result['limitations'].append('Research/evidence may precede export. Full initial-project handoff is required before business development; lookup/IR/media or completed flags do not satisfy it. Legacy converter IDs remain callable, not the primary bulk pipeline.')
    return result


def plan(mode, source_engine='unknown', engine_version=None, source_format=None,
         target_platform=None, acceptance_profile='scoped', change_contract=None, target_engine='unity', backend='none', lifecycle_stage=None, work_mode=None, delivery_level=None):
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
    if (target_engine!='unity' or mode=='research') and mode not in ('deliver','evidence'):
        names=[('调研流程与成本判断.md',['research_report'])] if mode in ('assess','evidence','research') else []
        if target_engine=='cocos' and mode not in ('assess','evidence','research'):
            names.append(('Cocos存量工程与目标工具.md#存量工程与迁移边界',['cocos_project','cocos_convert'] if mode in ('recover','port') else []))
        if backend=='go' and mode not in ('assess','research'):names.append(('Go服务端六服框架.md#六服职责与事务',['server_go_project'] if mode in ('recover','port') else []))
        if mode in ('feature','tuning','prototype','operate'):names.append(('变更合同与版本兼容.md#生命周期与变更合同',[]))
        if not names:
            from .common import GreaError
            raise GreaError('TARGET_REQUIRED','Choose a client target or Go backend for implementation.')
        return initial_project_pipeline(add_skill_route(dict(mode=mode,title='Research and explicitly selected target',target_engine=target_engine,backend=backend,
                    required_dimensions=required_dimensions(mode,source_engine,target_engine,backend),executed=False,
                    steps=[dict(reference=str(reference(n)),**section(n),tool_ids=t,phase='research' if '调研' in n else 'implementation',executed=False,grea_operations=[]) for n,t in names],
                    next_decision='review_research_decision' if mode in ('research','assess','evidence') else 'select_supported_format_and_scope',
                    task=dict(intent=mode,source_engine=source_engine,target_engine=target_engine,backend=backend,engine_version=engine_version,source_format=source_format,target_platform=target_platform,acceptance_profile=acceptance_profile,change_contract=change_contract,**meta),
                    limitations=['Plan and research recommendation do not authorize game development. Creator/Go tools have finite support; live runtime acceptance is separate.']),mode),mode)
    value = WORKFLOWS[mode]
    source_tools = []
    if source_format in ('apk', 'xapk'):
        source_tools = ['unpack_xapk']
    elif source_format == 'wxapkg':
        source_tools = ['unpack_wxapkg']
    stages = []
    unknown = source_engine == 'unknown' and mode in ('recover', 'port')
    steps = WORKFLOWS['evidence']['steps'] if unknown else value['steps']
    for name, tools in steps:
        tools = list(tools)
        phase = 'verification'
        if name == '原版运行与内容取证.md':
            tools = source_tools + ['video_manifest', 'video_sheet']
            phase = 'source_evidence'
        elif name == 'Unity来源工程重建.md#资源提取与引用恢复':
            tools = ['assetripper'] if source_engine == 'unity' else (['cocos_assets', 'cocos_modules'] if source_engine == 'cocos' else [])
            phase = 'source_evidence'
        elif name == 'Unity来源工程重建.md#可运行工程重建':
            if source_engine != 'unity':
                continue
            if source_format == 'mono':
                tools = ['ilspy']
            elif source_format == 'il2cpp':
                tools = ['cpp2il', 'il2cppdumper', 'ghidra']
            phase = 'implementation'
        elif name in ('已采用工程接续与三方合并.md#已采用工程的业务接续', 'UnityUI框架迁移.md'):
            phase = 'implementation'
        stages.append(dict(reference=str(reference(name)), **section(name), tool_ids=tools, phase=phase, executed=False))
    if source_engine in ('cocos', 'laya', 'other') and mode in ('recover', 'fix'):
        extra = [('跨引擎原生转换规范.md#原生转换规范', []), ('跨引擎原生转换规范.md#跨引擎移植与行为一致性', ['laya_contract_audit'] if source_engine == 'laya' else [])]
        stages = [dict(reference=str(reference(name)), **section(name), tool_ids=tools, phase='implementation', executed=False) for name, tools in extra] + stages
    if source_engine in SOURCE_MAPPINGS and mode in ('recover', 'fix', 'port'):
        stages.insert(1, dict(reference=str(reference(SOURCE_MAPPINGS[source_engine])), tool_ids=[], phase='implementation', executed=False))
    preferred = {'unity_dependency_audit': 'audit_unity_dependencies', 'unity_asset_ledger': 'snapshot_unity_assets', 'compare_traces': 'compare_gameplay_traces', 'audit_numeric_texture': 'inspect_numeric_texture'}
    for step in stages:
        step['grea_operations'] = [preferred[tool] for tool in step['tool_ids'] if tool in preferred]
    result=add_skill_route(dict(mode=mode, title=value['title'], baseline=value['baseline'],
                required_dimensions=required_dimensions(mode, source_engine,target_engine,backend), steps=stages,
                boundary=value['boundary'], source_engine=source_engine, executed=False,
                next_decision='define_change_contract' if mode in ('evolve','feature','tuning','prototype') and change_contract is None else ('identify_source_engine' if unknown else 'select_supported_format_and_scope'),
                task=dict(intent=mode, source_engine=source_engine, engine_version=engine_version,
                          source_format=source_format, target_platform=target_platform,
                          acceptance_profile=acceptance_profile, change_contract=change_contract,**meta),
                limitations=['Source identity is caller-declared; parser support must be checked against its adapter catalog.']),mode)
    if mode in ('reskin','evolve') and (not change_contract or change_contract['schema_version']==1):
        result['reskin_sequence']=[dict(stage=stage,outcome=outcome,executed=False) for stage,outcome in RESKIN_SEQUENCE]
        result['art_production']=(change_contract or {}).get('art_production')
        result['limitations'].append('The art sequence applies to a reskin-led task; an existing prototype is not style approval. Stage and completion references are caller declarations, not executed acceptance.')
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
    if backend=='go' and mode not in ('deliver','assess','research','evidence'):result['steps'].append(dict(reference=str(reference('Go服务端六服框架.md#六服职责与事务')),**section('Go服务端六服框架.md#六服职责与事务'),tool_ids=['server_go_project'],phase='implementation',executed=False,grea_operations=[]))
    return initial_project_pipeline(result,mode)
