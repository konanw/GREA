"""One exact runtime product projection, shared by builder and release verifier."""
import posixpath
import re
from urllib.parse import unquote,urlsplit,quote


# The public projection and its source audit exclude these paths.
# Private installation packages also carry the implementation needed at runtime.
INTERNAL_PREFIXES = (
    'src/grea/recovery/', 'src/grea/development/', 'src/grea/features/', 'src/grea/compat/',
    # Engineering I/O moved from development/ to kernel/ in 1.2.0; keep it internal.
    'src/grea/kernel/io.py', 'src/grea/kernel/errors.py', 'src/grea/kernel/output_limits.py',
    'src/grea/kernel/owned_fs.py', 'src/grea/kernel/candidate_snapshot.py',
    'tests/recovery/', 'tests/development/',
    'examples/development/', 'schemas/development/', 'schemas/recovery/',
    'scripts/recovery/', 'scripts/development/', 'modules/grea-recovery/',
)


def internal_source(name):
    return any(name == prefix.rstrip('/') or name.startswith(prefix) for prefix in INTERNAL_PREFIXES)


def runtime_file(name):
    return name.startswith(('src/grea/', 'schemas/', 'tools/'))


def included(name, *, bundle_runtime=False):
    if bundle_runtime and runtime_file(name):
        return True
    if name == 'scripts/sync_skill.py':
        return True
    return not (internal_source(name) or name.endswith('.gitignore') or
                # The complete sample games are several megabytes of pictures; links to them point to the repository.
                name.startswith(('.github/', 'scripts/', 'website/', 'examples/firefly-ferry/', 'examples/tide-toys/')) or
                name.startswith('tests/') and not name.startswith('tests/unity/'))


def project(source, revision, *, bundle_runtime=False):
    files = {name: value for name, value in source.items() if included(name, bundle_runtime=bundle_runtime)}
    for name,(raw,mode) in list(files.items()):
        if not name.endswith('.md') or (bundle_runtime and name.startswith('src/grea/')):
            continue
        def link(match):
            url=urlsplit(match[1].strip('<>'))
            if url.scheme or url.netloc or not url.path:return match[0]
            dest=posixpath.normpath(posixpath.join(posixpath.dirname(name),unquote(url.path)))
            if internal_source(dest) and not (bundle_runtime and runtime_file(dest)):
                raise ValueError(f'Public document links to internal source: {name} -> {dest}')
            exists=dest in source or any(p.startswith(dest.rstrip('/')+'/') for p in source)
            retained=dest in files or any(p.startswith(dest.rstrip('/')+'/') for p in files)
            if not exists or retained:return match[0]
            return ']('+'https://github.com/konanw/GREA/'+('blob' if dest in source else 'tree')+'/'+revision+'/'+quote(dest,safe='/')+('#'+url.fragment if url.fragment else '')+')'
        files[name]=(re.sub(r'\]\((<[^>]+>|[^\s)]+)\)',link,raw.decode('utf-8')).encode('utf-8'),mode)
    return files
