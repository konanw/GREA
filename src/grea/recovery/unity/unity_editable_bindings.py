"""Attach generated table readers to existing Unity scene objects with repeatable local IDs."""
from collections import defaultdict
from pathlib import Path
import re

from grea.recovery.io import inside, sha
from grea.recovery.unity.unity_editable_sources import require
from grea.recovery.unity.unity_export_object_map import HEADER


def stable_guid(relative):
    return sha(('grea/unity/editable-assets/1/' + relative).encode())[:32]


def attach_tables(project, tables, scripts_root):
    scenes = defaultdict(list)
    for table in tables:
        script_guid = stable_guid(f"{scripts_root}/{table['type']}.cs")
        table_guid = stable_guid(table['path'])
        for binding in table['bindings']:
            target = binding['target']
            # The reader follows the target label when its configured row or text changes.
            token = stable_guid(f"table-reader/{target['guid']}/{target['localId']}")
            binding['readerLocalId'] = str(int(token[:15], 16) + (1 << 60))
            scenes[target['asset']].append((binding, script_guid, table_guid))
    for scene, bindings in scenes.items():
        path = inside(project, scene)
        content = path.read_bytes()
        crlf = b'\r\n' in content
        raw = content.replace(b'\r\n', b'\n')
        headers = list(HEADER.finditer(raw))
        require(headers, 'Expected text-serialized scene: ' + scene)
        docs = {h[2].decode(): raw[h.start():headers[i+1].start() if i+1 < len(headers) else len(raw)]
                for i,h in enumerate(headers)}
        require(len(docs) == len(headers), 'Duplicate native scene local ID')
        for binding, script_guid, table_guid in bindings:
            target = binding['target']['localId']
            reader = binding['readerLocalId']
            component = docs.get(target, b'')
            require(component.startswith(f'--- !u!114 &{target}\n'.encode()) and reader not in docs,
                    'Source text component missing or new reader local ID occupied')
            owners = re.findall(rb'^  m_GameObject: \{fileID: (-?\d+)\}$', component, re.M)
            require(len(owners) == 1, 'Source text component has no unique owner')
            owner = owners[0].decode()
            game_object = docs.get(owner, b'')
            entry = f'  - component: {{fileID: {target}}}\n'.encode()
            require(game_object.startswith(f'--- !u!1 &{owner}\n'.encode()) and game_object.count(entry) == 1,
                    'Text component is absent from the owning GameObject')
            docs[owner] = game_object.replace(entry, entry + f'  - component: {{fileID: {reader}}}\n'.encode())
            docs[reader] = (f'--- !u!114 &{reader}\nMonoBehaviour:\n'
                            f'  m_GameObject: {{fileID: {owner}}}\n  m_Enabled: 1\n'
                            f'  m_Script: {{fileID: 11500000, guid: {script_guid}, type: 3}}\n'
                            f'  table: {{fileID: 4900000, guid: {table_guid}, type: 3}}\n'
                            f"  rowId: {binding['id']}\n  target: {{fileID: {target}}}\n").encode()
        revised = raw[:headers[0].start()] + b''.join(docs.values())
        path.write_bytes(revised.replace(b'\n',b'\r\n') if crlf else revised)


def pin_missing_metadata(work, native_paths):
    assets = work/'Assets'
    guids = [m.group(1) for f in assets.rglob('*.meta')
             for m in re.finditer(r'^guid: ([a-f0-9]{32})$',f.read_text(),re.M)]
    existing = set(guids)
    require(len(existing)==len(guids), 'Duplicate existing asset GUID')
    reserved = {stable_guid(path) for path in native_paths}
    require(len(reserved)==len(native_paths) and not existing.intersection(reserved),'Reserved GUID collision')
    for relative in native_paths:
        inside(work,relative).parent.mkdir(parents=True,exist_ok=True)
    for path in sorted(assets.rglob('*')):
        meta = Path(str(path)+'.meta')
        if path.suffix=='.meta' or meta.exists():
            continue
        guid = stable_guid(path.relative_to(work).as_posix())
        require(guid not in existing and guid not in reserved, 'Generated asset GUID already exists')
        existing.add(guid)
        meta.write_text('fileFormatVersion: 2\nguid: '+guid+'\n'+('folderAsset: yes\n' if path.is_dir() else ''), newline="\n")
