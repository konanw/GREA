"""One bounded view of package and Unity-source export inventories.

Derived from the original recovery tool's frozen source; MIT notice in licenses/RECOVERY-ORIGIN-MIT.txt.
"""
import re
import unicodedata
from grea.kernel.output_limits import MANIFEST_BYTES, MANIFEST_NODES
from grea.kernel.unity_version import UNITY_EDITOR, UNITY_PROFILE

PROFILES = {UNITY_PROFILE, 'cocos-3.8.8'}


class CandidateSnapshots:
    """Freeze and re-verify a candidate inventory within one failure domain."""

    def __init__(self, fail, io, limits, root_reader):
        self.fail, self.io, self.limits, self.root_reader = fail, io, limits, root_reader

    def snapshot(self, candidate):
        root = self.io.safe(candidate)
        names = [name for name in ('manifest.json','recovery-manifest.json') if (root/name).is_file()]
        if len(names) != 1: self.fail('CANDIDATE_MANIFEST', str(root), 'Expected one unambiguous owning manifest')
        raw = self.io.read(root/names[0], max_bytes=MANIFEST_BYTES)
        original = self.io.load(raw, max_nodes=MANIFEST_NODES)
        if original.get('schemaVersion') != 1: self.fail('UNSUPPORTED_CANDIDATE', str(root), 'Expected schema version 1')
        manifest = dict(original)
        if names[0] == 'recovery-manifest.json':
            identity = original.get('source',{}).get('sha256')
            if original.get('targetVersion') != UNITY_EDITOR or not re.fullmatch('[0-9a-f]{64}', identity or ''):
                self.fail('UNSUPPORTED_CANDIDATE', str(root), 'Unity recovery requires exact source identity and target version')
            manifest.update(targetProfile=UNITY_PROFILE, namespace=original.get('namespace') or 'unity-source/'+identity, scopeMode='whole-input')
        if manifest.get('targetProfile') not in PROFILES or not isinstance(manifest.get('namespace'),str) or not manifest['namespace']:
            self.fail('UNSUPPORTED_CANDIDATE', str(root), 'Expected a supported target profile and namespace')
        manifest['_manifestName'] = names[0]
        files = {}; folded = {}; checked_dirs={''}
        def check_directory(relative):
            if relative in checked_dirs:return
            check_directory(relative.rpartition('/')[0])
            if (root/relative).is_symlink():self.fail('SYMLINK_PATH',relative,'Manifest directory is a symbolic link')
            checked_dirs.add(relative)
        for item in manifest.get('files',[]):
            row = dict(item); path = row.get('path')
            if not isinstance(path,str) or '\\' in path or any(ord(c)<32 for c in path) or ':' in path or any(x in ('','.','..') for x in path.split('/')):
                self.fail('UNSAFE_PATH', str(path), 'Expected canonical relative path')
            check_directory(path.rpartition('/')[0])
            if (root/path).is_symlink():self.fail('SYMLINK_PATH',path,'Manifest file is a symbolic link')
            key = unicodedata.normalize('NFC',path).casefold()
            if path in files or path == names[0] or key in folded:
                self.fail('INVALID_MANIFEST', path, 'Duplicate, case-colliding or reserved path')
            folded[key] = path
            row.setdefault('owner','generated')
            if row['owner'] not in ('generated','retained','manual') or not re.fullmatch('[0-9a-f]{64}',row.get('sha256','')):
                self.fail('INVALID_MANIFEST',path,'Invalid owner or digest')
            files[path] = row
        if not files: self.fail('INVALID_MANIFEST',str(root),'Empty candidate inventory')
        manifest['limits'] = self.limits.check_inventory(list(files.values()),manifest,str(root))
        return root,manifest,files,self.io.sha(raw)

    def verify(self, root, files):
        allowed=set(files)|{'manifest.json','recovery-manifest.json'}
        for path in root.rglob('*'):
            if path.is_symlink():self.fail('SYMLINK_PATH',str(path),'Frozen candidate contains a symbolic link')
            if path.is_file() and path.relative_to(root).as_posix() not in allowed:
                self.fail('CANDIDATE_UNOWNED',path.relative_to(root).as_posix(),'Unknown file in frozen candidate')
        with self.root_reader(root) as view:
            for name,row in files.items():
                try:digest,size=view.digest(name)
                except FileNotFoundError:self.fail('CANDIDATE_DRIFT',name,'Owned file missing')
                if size != row['bytes'] or digest != row['sha256']:
                    self.fail('CANDIDATE_DRIFT',name,'Owned content differs from the frozen manifest')


def _default():
    from grea.kernel import io
    from grea.kernel import output_limits
    from grea.kernel.owned_fs import RootReader
    from grea.kernel.errors import fail
    return CandidateSnapshots(fail, io, output_limits, RootReader)


def snapshot(candidate):
    return _default().snapshot(candidate)


def verify(root, files):
    return _default().verify(root, files)
