"""Unity source format support: the reader's limits, plain unsupported-version errors, provider-compatible inputs."""
import contextlib
import json
import re
import subprocess
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from grea.recovery.io import read, sha, write_json
from grea.recovery.sources.compiled import fail

# UnityPy 1.25.4 reads serialized files up to format 23 (Unity 6000.5 and later) and UnityFS up to format 8.
MAX_SERIALIZED_FORMAT = 23
MAX_BUNDLE_FORMAT = 8
# AssetRipper 2.0.0 reads serialized files up to format 22 (Unity 2020.1 to 6000.4).
EXPORT_SERIALIZED_FORMAT = 22
FIRST_EXPORT_COMPAT_REVISION = (6000, 5)
NEWEST_VERIFIED_REVISION = (6000, 6)
MAX_INPUT = 128 * 1024 * 1024
UNSUPPORTED_EXIT = 3
# UnityPy raises these when a type tree blob uses a layout it does not know.
TYPE_TREE_MARKERS = ('type tree blob magic', 'type tree format version', 'iterative unpacking requires a buffer')


class UnsupportedUnitySource(ValueError):
    """The source was written by a Unity version whose file format GREA cannot read."""

    def __init__(self, facts, reason):
        self.facts = dict(facts)
        self.reason = reason
        revision = facts.get('unityRevision') or 'an unknown Unity version'
        formats = []
        if facts.get('serializedFormat') is not None:
            formats.append('serialized file format ' + str(facts['serializedFormat']))
        if facts.get('bundleFormat') is not None:
            formats.append('UnityFS format ' + str(facts['bundleFormat']))
        super().__init__(
            'Unity source version is not supported: ' + revision + (' (' + ', '.join(formats) + ')' if formats else '')
            + '. GREA reads serialized files up to format ' + str(MAX_SERIALIZED_FORMAT)
            + ' and UnityFS bundles up to format ' + str(MAX_BUNDLE_FORMAT) + '; ' + reason)

    def __reduce__(self):
        # Bundle readers run in process pools; the error must cross back intact.
        return type(self), (self.facts, self.reason)

    def as_dict(self):
        return dict(code='UNITY_SOURCE_VERSION_UNSUPPORTED', message=str(self), reason=self.reason,
                    maxSerializedFormat=MAX_SERIALIZED_FORMAT, maxBundleFormat=MAX_BUNDLE_FORMAT,
                    **{k: v for k, v in self.facts.items() if v is not None})


def _string(raw, offset):
    end = raw.find(b'\0', offset, offset + 64)
    if end < 0:
        return None, offset
    return raw[offset:end].decode('ascii', errors='replace'), end + 1


def container_facts(raw):
    """Container kind, UnityFS format and engine revision from the uncompressed header only."""
    for signature in (b'UnityFS\0', b'UnityRaw\0', b'UnityWeb\0'):
        if raw.startswith(signature):
            offset = len(signature)
            if len(raw) < offset + 4:
                return dict(container=signature[:-1].decode())
            bundle_format = int.from_bytes(raw[offset:offset + 4], 'big')
            _, offset = _string(raw, offset + 4)
            revision, _ = _string(raw, offset)
            return dict(container=signature[:-1].decode(), bundleFormat=bundle_format, unityRevision=revision or None)
    if raw.startswith(b'UnityWebData1.0\0'):
        return dict(container='UnityWebData1.0')
    return dict(container='serialized')


def revision_key(revision):
    match = re.match(r'(\d+)\.(\d+)', revision or '')
    if not match or match.group(1) == '0':
        return None
    return int(match.group(1)), int(match.group(2))


def _members(file):
    if hasattr(file, 'header') and hasattr(file, 'types'):
        yield file
        return
    for member in (getattr(file, 'files', None) or {}).values():
        yield from _members(member)


def check(env, facts):
    """Refuse a parsed source whose serialized files the reader only partly understood."""
    for file in _members(env.file if getattr(env, 'file', None) is not None else env):
        current = dict(facts, serializedFormat=file.header.version, unityRevision=str(file.unity_version) or facts.get('unityRevision'))
        if file.header.version > MAX_SERIALIZED_FORMAT:
            raise UnsupportedUnitySource(current, 'serialized file ' + file.name + ' uses a newer format')
        if file._enable_type_tree and any(t.node is None for t in [*file.types, *(getattr(file, 'ref_types', None) or [])]):
            raise UnsupportedUnitySource(current, 'serialized file ' + file.name + ' stores its type trees outside the file')
    return env


def load(raw):
    """UnityPy.load for source bytes or a source path. A format the reader does not know raises UnsupportedUnitySource."""
    import UnityPy
    if isinstance(raw, (str, Path)):
        with open(raw, 'rb') as stream:
            facts = container_facts(stream.read(256))
        raw = str(raw)
    else:
        facts = container_facts(raw)
    if (facts.get('bundleFormat') or 0) > MAX_BUNDLE_FORMAT:
        raise UnsupportedUnitySource(facts, 'the bundle uses a newer UnityFS format')
    try:
        # UnityPy prints parse failures; keep them off a command's JSON output.
        with contextlib.redirect_stdout(sys.stderr):
            env = UnityPy.load(raw)
    except Exception as error:
        key = revision_key(facts.get('unityRevision'))
        if (key and key > NEWEST_VERIFIED_REVISION) or any(m in str(error) for m in TYPE_TREE_MARKERS):
            detail = type(error).__name__ + (': ' + str(error).splitlines()[0][:200] if str(error) else '')
            raise UnsupportedUnitySource(facts, 'the reader failed with ' + detail) from error
        raise
    return check(env, facts)


def needs_export_compat(raw, revisions=()):
    """Whether the provider exporter needs a format-22 copy. The bundle header decides; a stripped header
    falls back to the engine versions the serialized files recorded. Unknown everywhere means no copy."""
    keys = [revision_key(container_facts(raw).get('unityRevision'))]
    if keys[0] is None:
        keys = [revision_key(r) for r in (revisions() if callable(revisions) else revisions)]
    return any(key and key >= FIRST_EXPORT_COMPAT_REVISION for key in keys)


def _type_identity(typ):
    nodes = None if typ.node is None else [(n.m_Level, n.m_Type, n.m_Name, n.m_ByteSize, n.m_Version, n.m_MetaFlag, n.m_TypeFlags)
                                           for n in typ.node.traverse()]
    return typ.class_id, typ.script_type_index, typ.old_type_hash, typ.script_id, nodes


def inventory(env):
    """Everything the provider reads except the serialized format number."""
    result = {}

    def visit(file, location):
        from UnityPy.files import SerializedFile
        if isinstance(file, SerializedFile):
            key = ('serialized', file.name)
            if key in result:
                raise ValueError('Ambiguous serialized file name')
            result[key] = (location, str(file.unity_version), file.target_platform, file._enable_type_tree,
                           [(e.path, e.guid, e.type) for e in file.externals],
                           [_type_identity(t) for t in [*file.types, *(getattr(file, 'ref_types', None) or [])]],
                           {obj.path_id: (obj.class_id, sha(obj.get_raw_data())) for obj in file.objects.values()})
        elif hasattr(file, 'files'):
            for name, member in file.files.items():
                visit(member, (*location, name))
        else:
            result['stream', location] = sha(file.bytes)

    visit(env.file, ())
    return result


def export_input(source, directory):
    """Rewrite format-23 serialized files in the format-22 layout the provider exporter reads.

    Format 23 only adds a content hash and size before each type tree and a header inside the blob;
    object data and type trees are unchanged, and the re-read must prove that.
    """
    raw = read(source, max_bytes=MAX_INPUT)
    facts = container_facts(raw)
    report = dict(schemaVersion=1, sourceSha256=sha(raw), container=facts['container'], unityRevision=facts.get('unityRevision'))
    try:
        env = load(raw)
    except UnsupportedUnitySource as error:
        write_json(directory / 'provider-input.json', dict(report, status='unsupported_source', unsupported=error.as_dict()))
        return
    files = list(_members(env.file))
    report['serializedFormats'] = sorted({f.header.version for f in files})
    if all(f.header.version <= EXPORT_SERIALIZED_FORMAT for f in files):
        write_json(directory / 'provider-input.json', dict(report, status='unchanged'))
        return
    before = inventory(env)
    for file in files:
        if file.header.version > EXPORT_SERIALIZED_FORMAT:
            file.header.version = EXPORT_SERIALIZED_FORMAT
            file.mark_changed()
    encoded = env.file.save(packer='none' if raw.startswith(b'UnityWebData1.0') else 'lz4')
    reopened = load(encoded)
    if inventory(reopened) != before or any(f.header.version > EXPORT_SERIALIZED_FORMAT for f in _members(reopened.file)):
        raise ValueError('Serialized identities, type trees, objects or resource streams changed in the provider input')
    for file in _members(reopened.file):
        for obj in file.objects.values():
            obj.read_typetree(check_read=True)
    target = directory / 'input' / Path(source).name
    target.parent.mkdir()
    target.write_bytes(encoded)
    write_json(directory / 'provider-input.json', dict(report, status='derived', derivedSerializedFormat=EXPORT_SERIALIZED_FORMAT,
                                                       derived='input/' + target.name, derivedSha256=sha(encoded)))


def provider_input(source, python, directory, timeout, revisions=()):
    """Return the container the provider exporter should read, and a receipt when it is a derived copy."""
    with Path(source).open('rb') as stream:
        header = stream.read(256)
    if not needs_export_compat(header, revisions):
        return Path(source), None
    directory.mkdir()
    worker = [str(python), '-I', '-B', '-X', 'utf8', str(Path(__file__).resolve()), str(source), str(directory)]
    log = directory / 'provider.log'
    try:
        with log.open('w', newline="\n") as stream:
            subprocess.run(worker, check=True, timeout=timeout, stdout=stream, stderr=subprocess.STDOUT)
    except (OSError, subprocess.SubprocessError) as error:
        fail('UNITY_PROVIDER_INPUT_FAILED', str(log), 'Provider-compatible input failed: ' + str(error))
    result = json.loads((directory / 'provider-input.json').read_bytes())
    if result['status'] == 'unsupported_source':
        fail('UNITY_SOURCE_VERSION_UNSUPPORTED', str(source), result['unsupported']['message'])
    if result['status'] == 'unchanged':
        return Path(source), result
    return directory / result['derived'], result


if __name__ == '__main__':
    export_input(Path(sys.argv[1]), Path(sys.argv[2]))
