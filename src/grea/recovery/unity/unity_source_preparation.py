"""Turn the Player data and bundles of a mini game into plain Unity files that the conversion reads.

A mini game is published in ways a Unity exporter does not know. Each is undone here once, on copies, so that the
conversion itself only meets ordinary Unity files:

- Tuanjie and Unity for China write other object layouts (``unity_edition_layouts``);
- WeChat's texture tool leaves a file name in place of the pixels; the pixels are ASTC or PNG files beside the bundles;
- Sprites of late-bound atlases do not name their atlas; the key of their render data does;
- bundles may be built without their Unity version, or be kept in several versions.

A container that cannot be read is left out and named in the report; the others are not affected. Pixels that were not
given are replaced by a plain gray picture of the same size, so that Sprites and Prefabs keep their structure.

The module also runs as a script under the managed UnityPy interpreter: ``unity_source_preparation.py JOB RESULT``.
"""
import contextlib
import io
import json
import re
import struct
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import unquote

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from grea.recovery.unity import unity_edition_layouts as editions  # noqa: E402
from grea.recovery.unity.unity_source_formats import load  # noqa: E402

WEB = (b'UnityWebData1.0\0', b'TuanjieWebData1.0\0')
MAX_CONTAINER = 128 * 1024 ** 2
ASTC_MAGIC = b'\x13\xab\xa1\x5c'
ASTC_FORMATS = {4: 48, 5: 49, 6: 50, 8: 51, 10: 52, 12: 53}
RGBA32 = 4
# One ASTC block that states a constant color: mid gray, opaque.
GRAY = bytes.fromhex('fcfdffffffffffff') + struct.pack('<4H', 0x8000, 0x8000, 0x8000, 0xffff)
STUB = re.compile(r'(.+\.[0-9a-f]{8})(?:_\d*#+)?')
# Bytes of one 4x4 block by texture format number, for the formats whose data may be missing.
BLOCKS = {10: 8, 12: 16, 24: 16, 25: 16, 26: 8, 27: 16, 34: 8, 41: 8, 42: 8, 43: 16, 44: 16, 45: 8, 46: 8, 47: 16}
WEBGL = 20
# Files of the engine itself; every Editor has them.
BUILT_IN = re.compile(r'(?i)^(?:unity|tuanjie)[ _](?:default[ _]resources|builtin[ _]extra|editor[ _]resources)$')
VERSIONLESS = re.compile(r'(?:0\.0\.0|5\.x\.x)?')
RENAMES = (('tuanjie_builtin_extra', 'unity_builtin_extra'), ('tuanjie default resources', 'unity default resources'),
           ('tuanjie_default_resources', 'unity_default_resources'), ('data.tj3d', 'data.unity3d'))


def unity_name(name):
    for theirs, ours in RENAMES:
        name = name.replace(theirs, ours)
    return name


# -- WebGL data ------------------------------------------------------------------------------------------------------


def web_files(raw):
    """[(name, bytes)] of a WebGL data file, or None when it is another container."""
    signature = next((item for item in WEB if raw.startswith(item)), None)
    if signature is None:
        return None
    at = len(signature)
    end, at, rows = struct.unpack_from('<I', raw, at)[0], at + 4, []
    while at < end:
        offset, size, length = struct.unpack_from('<III', raw, at)
        if offset + size > len(raw):
            raise ValueError('The WebGL data file is cut off')
        rows.append((raw[at + 12:at + 12 + length].decode('utf-8'), raw[offset:offset + size]))
        at += 12 + length
    return rows


def web_data(rows):
    names = [name.encode() for name, _ in rows]
    at = len(WEB[0]) + 4 + sum(12 + len(name) for name in names)
    head = bytearray(WEB[0] + struct.pack('<I', at))
    for name, (_, data) in zip(names, rows, strict=True):
        head += struct.pack('<III', at, len(data), len(name)) + name
        at += len(data)
    return bytes(head) + b''.join(data for _, data in rows)


def _unity_part(name):
    return name in ('data.unity3d', 'data.tj3d') or 'default_resources' in name or 'default resources' in name


def parts(raw):
    """[(name or None, environment)] of the Unity files in one container."""
    rows = web_files(raw)
    blobs = [(None, raw)] if rows is None else [(name, data) for name, data in rows if _unity_part(name)]
    return rows, [(name, load(blob)) for name, blob in blobs]


# -- textures --------------------------------------------------------------------------------------------------------


def stub(data):
    """The file name that stands in place of pixels, or None."""
    if not 10 < len(data) < 258 or data[0] != len(data) - 1:
        return None
    try:
        match = STUB.fullmatch(data[1:].decode('utf-8'))
    except UnicodeDecodeError:
        return None
    return unquote(match[1]) if match else None


def astc(raw, width, height):
    """(texture format, pixel data) of an ASTC file of exactly this size, or None."""
    if raw[:4] != ASTC_MAGIC or len(raw) < 16 or raw[4] != raw[5] or raw[6] != 1 or raw[4] not in ASTC_FORMATS:
        return None
    block = raw[4]
    if [int.from_bytes(raw[at:at + 3], 'little') for at in (7, 10, 13)] != [width, height, 1]:
        return None
    size = (width + block - 1) // block * ((height + block - 1) // block) * 16
    return (ASTC_FORMATS[block], raw[16:16 + size]) if len(raw) >= 16 + size else None


def picture(raw, width, height):
    """(texture format, pixel data) of a downloaded picture, or None when it does not belong to the texture."""
    if raw.startswith(ASTC_MAGIC):
        return astc(raw, width, height)
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(raw)).convert('RGBA')
    except OSError:
        return None
    # The texture tool keeps Unity's row order, bottom row first.
    return (RGBA32, image.tobytes()) if image.size == (width, height) else None


def restore_textures(asset, pictures, report):
    changed = False
    for obj in asset.objects.values():
        if obj.class_id != editions.TEXTURE:
            continue
        try:
            value = obj.read_typetree()
        except Exception:  # noqa: BLE001 - the library raises many kinds for a layout that does not fit
            report['unreadTextures'] += 1
            continue
        width, height, data = value['m_Width'], value['m_Height'], bytes(value['image data'])
        if (value.get('m_StreamData') or {}).get('size') or not width or not height:
            continue
        name = stub(data)
        whole = (width + 3) // 4 * ((height + 3) // 4) * BLOCKS.get(value['m_TextureFormat'], 0)
        if name is None and len(data) >= max(whole, 2):
            continue
        found = picture(Path(pictures[name]).read_bytes(), width, height) if name in pictures else None
        if found:
            report['texturesRestored'] += 1
        else:
            found = ASTC_FORMATS[8], GRAY * ((width + 7) // 8 * ((height + 7) // 8))
            # Without a name it is a built-in picture that the tool emptied, not one of the game.
            if name:
                report['missing'].append(dict(texture=value['m_Name'], file=name, width=width, height=height,
                                              reason='size differs' if name in pictures else 'not given'))
        value['m_TextureFormat'], value['image data'] = found
        value['m_CompleteImageSize'], value['m_MipCount'] = len(found[1]), 1
        obj.save_typetree(value)
        changed = True
    if changed:
        asset.mark_changed()


# -- atlases ---------------------------------------------------------------------------------------------------------


def render_key(key):
    guid, number = key
    return f"{'-'.join(str(part) for part in guid.values())}:{number}"


def atlas_entries(asset):
    """(render key, path id) of the Sprites an atlas holds; a variant repeats its master at another size."""
    for obj in asset.objects.values():
        if getattr(obj.type, 'name', '') != 'SpriteAtlas':
            continue
        with contextlib.suppress(Exception):  # an unread atlas leaves its Sprites as they are
            value = obj.read_typetree()
            if not value.get('m_IsVariant'):
                yield from ((render_key(key), obj.path_id) for key, _ in value['m_RenderDataMap'])


def bind_atlases(asset, atlases, report):
    """Name the atlas in Sprites that only the game's code would connect to it."""
    from UnityPy.files.SerializedFile import FileIdentifier

    files = {external.name.lower(): index for index, external in enumerate(asset.externals, 1)}
    changed = False
    for obj in asset.objects.values():
        if getattr(obj.type, 'name', '') != 'Sprite':
            continue
        try:
            value = obj.read_typetree()
        except Exception:  # noqa: BLE001
            continue
        if value['m_SpriteAtlas']['m_PathID'] or value['m_RD']['texture']['m_PathID']:
            continue
        found = atlases.get(render_key(value['m_RenderDataKey']))
        if found is None:
            report['spritesWithoutAtlas'] += 1
            continue
        name, path_id = found
        if name == asset.name:
            file_id = 0
        elif name.lower() in files:
            file_id = files[name.lower()]
        else:
            external = FileIdentifier.__new__(FileIdentifier)
            external.temp_empty, external.guid, external.type, external.path = '', bytes(16), 0, f'archive:/{name}/{name}'
            asset.externals.append(external)
            file_id = files[name.lower()] = len(asset.externals)
        value['m_SpriteAtlas'] = dict(m_FileID=file_id, m_PathID=path_id)
        obj.save_typetree(value)
        report['spritesBound'] += 1
        changed = True
    if changed:
        asset.mark_changed()


# -- containers ------------------------------------------------------------------------------------------------------


def _quiet(work, argument):
    """Run one worker step; the library prints parse failures, which belong in the report instead."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            return work(argument)
        except Exception as error:  # noqa: BLE001 - one damaged container must not stop the others
            return dict(failure=f'{type(error).__name__}: {str(error).splitlines()[0][:400] if str(error) else ""}')


def _scan(path):
    _, found = parts(Path(path).read_bytes())
    assets = [asset for _, env in found for asset in env.assets]
    if not assets:
        raise ValueError('No Unity file inside')
    # The built-in resources are older than the Editor that built the game.
    built = [asset for name, env in found for asset in env.assets if name is None or 'default' not in name] or assets
    return dict(names=[asset.name for asset in assets], versions=sorted({str(asset.unity_version).split('\n', 1)[0] for asset in built}),
                needs=sorted({external.name for asset in assets for external in asset.externals if external.name}),
                atlases=[(key, asset.name, path_id) for asset in assets for key, path_id in atlas_entries(asset)])


def scan(path):
    return _quiet(_scan, path)


_SHARED = {}


def _share(atlases, pictures, version):
    import UnityPy

    _SHARED.update(atlases=atlases, pictures=pictures, version=version)
    if version:
        UnityPy.config.FALLBACK_UNITY_VERSION = version


def _saved(env):
    """The bytes of an edited environment, under the names Unity itself uses."""
    file = env.file
    if not hasattr(file, 'version_engine'):  # a single serialized file, not a bundle
        return file.save()
    file.files = {unity_name(key): value for key, value in file.files.items()}
    file.version_engine = str(env.assets[0].unity_version)
    return file.save(packer='lz4')


def _plain(env, report):
    """Give every file its Unity version and Unity's own layouts, or return None when nothing had to change."""
    changed = False
    for asset in env.assets:
        if VERSIONLESS.fullmatch(str(asset.unity_version)) and _SHARED['version']:
            asset.set_version(_SHARED['version'])
            changed = True
        if (unread := editions.to_unity(asset)) is not None:
            report['unread'].update(unread)
            asset.name = unity_name(asset.name)
            for external in asset.externals:
                external.path = unity_name(external.path)
            changed = True
        if int(asset._m_target_platform) != WEBGL:
            asset._m_target_platform = WEBGL
            changed = True
        if changed:
            asset.mark_changed()
    return _saved(env) if changed else None


def _rewrite(row):
    raw = Path(row['path']).read_bytes()
    rows, found = parts(raw)
    report = Counter(texturesRestored=0, unreadTextures=0, spritesBound=0, spritesWithoutAtlas=0)
    report['missing'], report['unread'] = [], Counter()
    written = {}
    for name, env in found:
        if plain := _plain(env, report):
            written[name], env = plain, load(plain)
        for asset in env.assets:
            restore_textures(asset, _SHARED['pictures'], report)
            bind_atlases(asset, _SHARED['atlases'], report)
        if any(asset.is_changed for asset in env.assets):
            written[name] = _saved(env)
    if rows is None:
        encoded = written.get(None, raw)
    else:
        encoded = web_data([(unity_name(name), written.get(name, data)) for name, data in rows])
    if len(encoded) > MAX_CONTAINER:
        raise ValueError('The prepared container is larger than 128 MiB')
    if written:  # what was written must be readable again
        parts(encoded)
    Path(row['output']).write_bytes(encoded)
    return dict(report, unread=dict(report['unread']), bytes=len(encoded), changed=bool(written))


def rewrite(row):
    return _quiet(_rewrite, row)


def _pooled(work, rows, jobs, *shared):
    if jobs <= 1 or len(rows) < 8:
        import UnityPy

        before = UnityPy.config.FALLBACK_UNITY_VERSION
        try:
            _share(*shared)
            return [work(row) for row in rows]
        finally:
            UnityPy.config.FALLBACK_UNITY_VERSION = before
    with ProcessPoolExecutor(min(jobs, len(rows)), initializer=_share, initargs=shared) as pool:
        return list(pool.map(work, rows, chunksize=4))


def prepare(containers, pictures, version=None, jobs=1):
    """Rewrite the containers, ``[{path, output}]`` with the newest first. Returns one row for each, in their order.

    ``status`` is ``prepared``, ``superseded`` (an older copy of files that a newer container holds) or ``unreadable``.
    ``version`` is the Unity version of containers that record none; by default the one most of the others record.
    """
    paths = [row['path'] for row in containers]
    scans = _pooled(scan, paths, jobs, {}, {}, version)
    recorded = Counter(found for row in scans for found in row.get('versions', ()) if not VERSIONLESS.fullmatch(found))
    version = version or (recorded.most_common(1)[0][0] if recorded else None)
    if version:
        again = [index for index, row in enumerate(scans) if 'built without its engine version' in row.get('failure', '')]
        for index, row in zip(again, _pooled(scan, [paths[index] for index in again], jobs, {}, {}, version), strict=True):
            scans[index] = row
    taken, atlases, ambiguous, rows, work = {}, {}, set(), [], []
    for index, (container, found) in enumerate(zip(containers, scans, strict=True)):
        row = dict(container, status='unreadable', reason=found.get('failure'))
        rows.append(row)
        if 'failure' in found:
            continue
        # Older copies come later in the list. Two files of one name would make every reference to it ambiguous.
        if clash := next((name for name in found['names'] if name.lower() in taken), None):
            row.update(status='superseded', reason=f"{clash} is taken from {Path(paths[taken[clash.lower()]]).name}")
            continue
        taken.update({name.lower(): index for name in found['names']})
        for key, name, path_id in found['atlases']:
            if atlases.setdefault(key, (name, path_id)) != (name, path_id):
                ambiguous.add(key)
        row.update(status='prepared', reason=None, versions=found['versions'], names=found['names'], needs=found['needs'])
        work.append(row)
    for key in ambiguous:
        del atlases[key]
    for row, result in zip(work, _pooled(rewrite, work, jobs, atlases, pictures, version), strict=True):
        if 'failure' in result:
            row.update(status='unreadable', reason=result['failure'])
        else:
            row.update(result)
    absent = Counter(name for row in rows if row['status'] == 'prepared' for name in row['needs']
                     if name.lower() not in taken and not BUILT_IN.search(name))
    return dict(schemaVersion=1, unityVersion=version, containers=rows,
                absent=[dict(name=name, users=users) for name, users in absent.most_common()])


def main(job_path, result_path):
    job = json.loads(Path(job_path).read_text(encoding='utf-8'))
    result = prepare(job['containers'], job['pictures'], job.get('version'), job.get('jobs', 1))
    Path(result_path).write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main(*sys.argv[1:3])
