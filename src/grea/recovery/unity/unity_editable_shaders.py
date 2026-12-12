"""Promote explicitly pinned, target-compatible ShaderLab in a copied Unity source project."""
from pathlib import Path
import re
import shutil

from grea.recovery.io import inside, sha
from grea.recovery.unity.unity_asset_references import remap_pointers
from grea.recovery.unity.unity_editable_sources import require


def project_shaders(sources, specs, work, read_pin):
    by_name = {}
    for move in sources.lookup.moves.values():
        rel = move['target']
        if not rel.startswith('Assets/') or not rel.endswith('.asset'):
            continue
        rows = sources.lookup.documents(move)
        if len(rows) == 1 and rows[0][0] == '48':
            by_name.setdefault(rows[0][2], []).append((move, int(rows[0][1])))
    origins = {}
    for k, obj in sources.lookup.objects.items():
        if obj['type'] == 'Shader':
            name = obj.get('data',{}).get('m_ParsedForm',{}).get('m_Name')
            origins.setdefault(name, []).append(k)
    resolved = {}
    targets = {}
    for row in specs:
        k = sources.select(row['source'])
        obj = sources.lookup.objects[k]
        name = obj['data']['m_ParsedForm']['m_Name']
        require(k not in resolved and origins.get(name)==[k] and len(by_name.get(name,[]))==1,
                'Source Shader does not identify a unique exported program: '+name)
        move, local = by_name[name][0]
        original = inside(work,move['target'])
        shader = original.with_suffix('.shader')
        source = read_pin(row)
        program = source.read_bytes()
        require(re.findall(r'^\s*Shader\s+"([^"]+)"',program.decode('utf-8-sig'),re.M)==[name] and
                sha(program)==row['sha256'] and not shader.exists(), 'Target ShaderLab identity differs: '+name)
        for inc in row.get('includes',[]):
            file = read_pin(inc)
            require(file.suffix in ('.cginc','.hlsl') and file.parent==source.parent, 'Expected pinned sibling shader include')
            output = shader.parent/file.name
            if output.exists():
                require(output.read_bytes()==file.read_bytes(),'Shader includes collide')
            else:
                shutil.copyfile(file,output)
        shader.write_bytes(program)
        guid = move['guid']
        meta = Path(str(original)+'.meta')
        require(re.findall(r'^guid: ([0-9a-f]{32})$',meta.read_text(),re.M)==[guid], 'Exported shader GUID differs')
        Path(str(shader)+'.meta').write_text('fileFormatVersion: 2\nguid: '+guid+'\n', newline="\n")
        original.unlink()
        meta.unlink()
        path = shader.relative_to(work).as_posix()
        targets[guid] = local,guid,4800000,path
        resolved[k]=dict(shader=path,shaderName=name,shaderSha256=row['sha256'],shaderSource=row['source'],guid=guid,
                         includes={Path(inc['path']).name:inc['sha256'] for inc in row.get('includes',[])})
    if targets:
        for root in ('Assets','ProjectSettings'):
            for path in (work/root).rglob('*'):
                if path.suffix not in ('.asset','.mat','.anim','.controller','.unity','.prefab','.shadervariants','.renderTexture'):
                    continue
                raw=path.read_bytes()
                if raw.startswith(b'%YAML'):
                    revised=remap_pointers(raw,targets)
                    if revised!=raw:
                        path.write_bytes(revised)
    return resolved
