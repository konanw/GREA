"""Select the Creator API baseline independently of the file serialization dialect."""
import re

from .compiled import fail

BUNDLE = re.compile(r'cocos-([23]\.\d+(?:\.\d+)?)-bundle\Z')
VERSION = re.compile(r'[23]\.\d+\.\d+(?:[-+][\w.-]+)?\Z')
BASELINES = {'2': '2.4', '3': '3.8'}
SPECIAL = {'2.4.11': 'cocos-2.4.11-bundle', '3.4.1': 'cocos-3.4.1-bundle'}
DEFAULT = {'2': 'cocos-2.4.15-bundle', '3': 'cocos-3.8.7-bundle'}


def select(evidence, declared=None):
    if declared and not declared.startswith('cocos-'):
        return None
    exact = {str(e['version']) for e in evidence if e.get('version') not in (None, 'unknown')}
    if len(exact) > 1:
        fail('SOURCE_ENGINE_PROFILE_CONFLICT', 'engine', 'Source records declare conflicting Creator versions')
    version = next(iter(exact), None)
    match = BUNDLE.fullmatch(declared or '')
    profile_version = match[1] if match else (declared.split('-')[1] if declared else None)
    if profile_version and version and (profile_version.split('.')[0] != version.split('.')[0] or
            profile_version.count('.') == 2 and profile_version != version):
        fail('SOURCE_ENGINE_PROFILE_CONFLICT', 'engine', 'Source and explicitly declared Creator version disagree')
    if version is None and profile_version and profile_version.count('.') == 2:
        version = profile_version
    major = (version or profile_version or '').partition('.')[0]
    if major not in BASELINES:
        return None
    if version and not VERSION.fullmatch(version):
        fail('UNSUPPORTED_VERSION', 'engine', 'Invalid Creator version declaration')
    if declared and declared.endswith(('-project','-resource')):
        adapter = declared
    elif any(e['kind'] == 'editable-cocos-project' for e in evidence) and major == '2':
        adapter = 'cocos-2.4.15-project'
    elif major == '2' and not any(e['kind'] == 'cocos-bundle-config' for e in evidence) and (
            version == '2.1.2' and not match or any(e['kind'] == 'legacy-creator-settings' for e in evidence)):
        adapter = 'cocos-2.1.2-resource'
    else:
        adapter = SPECIAL.get(version, DEFAULT[major])
        if version and version.startswith('3.4.'):
            adapter = SPECIAL['3.4.1']
    return dict(sourceVersion=version, declaredProfile=declared, baseline=BASELINES[major], baselineId=BASELINES[major].replace('.', ''),
                serializationProfile=adapter)
