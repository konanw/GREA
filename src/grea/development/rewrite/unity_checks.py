"""Opt-in Unity source gates used by item verification and integration."""
from pathlib import Path

from . import lifted_residue, measure


def validate(item, settings):
    for key in ('liftedResidue', 'serializedLayout'):
        if key in item and not isinstance(item[key], bool):
            raise ValueError(f'{key} must be a boolean')
    if (item.get('liftedResidue') or 'liftedResiduePatterns' in item or 'liftedResidueAllowed' in item
            or 'liftedResiduePatterns' in settings):
        lifted_residue.rules(item, settings)
    if item.get('serializedLayout'):
        baseline = settings.get('serializedLayoutBaseline')
        if not isinstance(baseline, str) or not Path(baseline).is_absolute():
            raise ValueError('serializedLayout requires settings.serializedLayoutBaseline (absolute Unity project or self-comparison report path)')


def prompt(item, settings):
    lines = []
    if item.get('liftedResidue'):
        try:
            rules, allowed = lifted_residue.rules(item, settings)
        except ValueError as error:
            lines.append(f'提升残留检查配置错误：{error}')
        else:
            lines.append('范围内不得保留提升残留（正则）：' + '、'.join(f'`{rule.pattern}`' for rule in rules) + '。')
            lines.extend(f'- 例外 `{row["path"]}` 中的 `{row["pattern"]}`：{row["reason"]}' for row in allowed)
    if item.get('serializedLayout'):
        lines.append('保留基线资产绑定的脚本和序列化数据类型的全名、程序集、脚本 GUID、已有序列化字段和序列化特性。'
                     '允许新增字段及调整顺序。')
    return '\n'.join(lines)


def _scopes(item):
    if 'scope' in item:
        return item['scope']
    if item['kind'] == 'removal':
        return ()
    scopes = measure.scope(item)
    scopes.extend(c['path'] for f in item['features'] for c in f['classes'])
    if item['kind'] == 'service':
        scopes.extend(measure.SCRIPTS + name for name in ('Gameplay/Core', 'Domain/Core'))
    return scopes


def _layout_failures(result):
    messages = dict(
        typeMissing='类型缺失', typeNameChanged='类全名变更', assemblyChanged='程序集变更',
        scriptGuidChanged='脚本 GUID 变更', serializationKindChanged='类型序列化资格变更',
        fieldMissing='字段缺失（删除、改名或失去序列化资格）', fieldRenamed='字段改名',
        fieldTypeChanged='字段类型变更', fieldAttributesChanged='字段序列化特性变更',
        unresolvedScript='脚本 GUID 无法唯一绑定到组件类型', duplicateScriptGuid='脚本 GUID 重复',
        scriptBindingMissing='资源原有脚本绑定缺失', scriptBindingChanged='资源原有脚本绑定变更',
    )
    changes = result['changes']
    failures = []
    for row in changes[:10]:
        code = row['code']
        location = row.get('path') or ', '.join(row.get('paths', []))
        target = '.'.join(s for s in (row.get('type'), row.get('field')) if s) or row.get('guid')
        if code == 'fieldRenamed':
            target += ' → ' + row['after']['name']
        elif code == 'fieldTypeChanged':
            target += f'（{row["before"]["typeIdentity"]} → {row["after"]["typeIdentity"]}）'
        elif code in ('typeNameChanged', 'assemblyChanged', 'scriptGuidChanged', 'serializationKindChanged'):
            target += f'（{row["before"]} → {row["after"]}）'
        failures.append(f'序列化布局不变检查：{messages[code]} {target}（{location}）')
    if len(changes) > 10:
        failures.append(f'另有 {len(changes) - 10} 处序列化布局问题，见检查报告。')
    return failures


def check(work, item, settings):
    if not (item.get('liftedResidue') or item.get('serializedLayout')):
        return {}, []
    metrics, failures = {}, []
    try:
        validate(item, settings)
        if item.get('liftedResidue'):
            result = lifted_residue.inspect(work, scopes=_scopes(item), config=item, settings=settings)
            metrics['liftedResidue'] = result
            if result['matches']:
                locations = list(dict.fromkeys(f'{r["path"]}:{r["line"]} {r["text"]}' for r in result['examples']))
                failures.append(f'范围内仍有 {result["matches"]} 处提升残留（{result["matchedFiles"]} 个文件）：'
                                + '、'.join(locations[:10]))
        if item.get('serializedLayout'):
            from . import serialized_layout
            result = serialized_layout.compare(settings['serializedLayoutBaseline'], work)
            metrics['serializedLayout'] = result
            failures.extend(_layout_failures(result))
    except (OSError, ValueError, KeyError) as error:
        failures.append(f'Unity 源码自动检查未完成：{error}')
    return metrics, failures
