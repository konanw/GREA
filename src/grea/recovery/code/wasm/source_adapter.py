"""Reusable, pinned source ABI settings; no implicit game/version detection."""
import json
from grea.kernel.io import safe
from grea.recovery.code.wasm.unity_method_overlay import pinned

KEYS={'metadataRegistrationAddress','codeRegistrationAddress','delegateBindings','classInitializerBindings','allocatorBindings','runtimeCheckBindings','staticMemoryInitialization','exceptionBindings','targetApiBindings'}

def expand(spec,base):
    if 'sourceAdapter'not in spec:return spec
    pin=spec['sourceAdapter']
    if not isinstance(pin,dict) or set(pin)!={'path','sha256'}:raise ValueError('Pinned source adapter required')
    raw=pinned(safe(base/pin['path']),pin['sha256'])
    if len(raw)>2*1024**2:raise ValueError('Source adapter exceeds budget')
    profile=json.loads(raw)
    if not isinstance(profile,dict) or not isinstance(profile.get('bindings'),dict):raise ValueError('Source adapter object/bindings required')
    if profile.get('schemaVersion')!=1 or profile.get('abi')!='il2cpp-wasm32-v29' or set(profile.get('bindings',{}))-KEYS:raise ValueError('Unsupported source adapter ABI/keys')
    if profile.get('source')!={k:spec[k]for k in ('metadata','dump','segments')}:raise ValueError('Source adapter belongs to another pinned source')
    merged=dict(spec)
    for k,v in profile['bindings'].items():
        if k in merged and merged[k]!=v:raise ValueError('Conflicting request/source adapter binding: '+k)
        merged[k]=v
    return merged
