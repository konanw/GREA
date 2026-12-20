"""Adapt the debug UUID tables of Creator 2.4 and 3.x to the same index contract as optimized bundles."""
from .compiled import array, fail


def normalize(config):
    if config.get('debug') is not True:
        return config
    uuids = array(config.get('uuids'), '$.uuids')
    if len(uuids)>50000 or any(not isinstance(key,str) for key in uuids):
        fail('INVALID_IDENTITIES', '$.uuids', 'Invalid debug UUID table')
    lookup = {key:i for i,key in enumerate(uuids)}
    def index(key,where):
        if not isinstance(key,str) or key not in lookup:
            fail('INVALID_REFERENCE',where,'Debug UUID is absent from the bundle UUID table')
        return lookup[key]
    for name in ('paths','packs','scenes','versions'):
        if not isinstance(config.get(name,{}),dict):
            fail('INVALID_CONFIG','$.'+name,'Expected a debug bundle table')
    types = list(array(config.get('types',[]),'$.types'))
    if any(not isinstance(value,str) for value in types):
        fail('INVALID_CONFIG','$.types','Expected type names')
    type_ids = {value:i for i,value in enumerate(types)}
    paths = {}
    for key, path in config.get('paths',{}).items():
        if not isinstance(path,list) or len(path)<2 or not isinstance(path[1],str):
            fail('INVALID_PATH_TABLE','$.paths','Expected debug path and type name')
        if path[1] not in type_ids:
            type_ids[path[1]] = len(types)
            types.append(path[1])
        paths[str(index(key,'$.paths'))] = [path[0],type_ids[path[1]],*path[2:]]
    packs = {key:[index(v,'$.packs.'+key) for v in array(members,'$.packs.'+key)]
             for key,members in config.get('packs',{}).items()}
    redirect = list(array(config.get('redirect',[]),'$.redirect'))
    for i in range(0,len(redirect),2):redirect[i] = index(redirect[i],'$.redirect')
    scenes = {name:index(key,'$.scenes') for name,key in config.get('scenes',{}).items()}
    versions = {}
    for folder, pairs in config.get('versions',{}).items():
        converted = list(array(pairs,'$.versions.'+folder))
        for i in range(0,len(converted),2):
            value = converted[i]
            if isinstance(value,str) and value in lookup:
                converted[i] = lookup[value]
        versions[folder] = converted
    return dict(config,paths=paths,types=types,packs=packs,redirect=redirect,scenes=scenes,versions=versions)
