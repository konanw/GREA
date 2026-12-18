"""Files that an installed plugin leaves in the user's home folder, and the only places where it may leave them.

Every place here is also listed, with the reason, in docs/安装与平台.md and docs/en/installation.md; a repository test
compares them. A new place belongs in GREA's managed folder first. Add it here only when it cannot move."""
import os
from pathlib import Path
import platform

from plugin_bundle import check

UV_CACHE, UV_DATA, UNITY = 'uv cache', 'uv Python', 'Unity CLI'
REGISTERED = {
    'Darwin': {'.cache/uv': UV_CACHE, '.local/share/uv': UV_DATA, 'Library/Application Support/UnityHub': UNITY},
    'Linux': {'.cache/uv': UV_CACHE, '.local/share/uv': UV_DATA, '.config/unityhub': UNITY},
    'Windows': {'AppData/Local/uv': UV_CACHE, 'AppData/Roaming/uv': UV_DATA, 'AppData/Roaming/UnityHub': UNITY},
}
# A developer's own redirections would hide a write that other users get. uv is the user's own program and keeps its
# settings, so a cache shared through UV_CACHE_DIR stays usable.
REDIRECTIONS = ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'DOTNET_BUNDLE_EXTRACT_BASE_DIR',
                'DOTNET_CLI_HOME', 'NUGET_PACKAGES', 'PIXI_HOME', 'PIXI_CACHE_DIR', 'RATTLER_CACHE_DIR', 'RATTLER_HOME',
                'GOPATH', 'GOCACHE', 'GOMODCACHE', 'GOENV', 'TEST_TELEMETRY_DIR')


def isolated(env, home):
    """Copy of an environment whose home folder is the new, empty folder `home`.

    Windows programs that ask the system for the profile folder, instead of reading these variables, are not covered."""
    home.mkdir()
    result = {key: value for key, value in env.items() if key.upper() not in REDIRECTIONS}
    result['HOME'] = str(home)
    if os.name == 'nt':
        folders = dict(APPDATA=home / 'AppData/Roaming', LOCALAPPDATA=home / 'AppData/Local')
        for folder in folders.values():
            folder.mkdir(parents=True)
        result = {key: value for key, value in result.items() if key.upper() not in (*folders, 'USERPROFILE')}
        result.update(USERPROFILE=str(home), HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):],
                      **{key: str(folder) for key, folder in folders.items()})
    return result


def unpacked_programs(env, system=None):
    """Where single-file .NET programs unpack themselves on Windows by default: the temporary folder, not the home."""
    folder = Path(env.get('TEMP') or env.get('TMP') or '.') / '.net'
    return set(folder.iterdir()) if (system or platform.system()) == 'Windows' and folder.is_dir() else set()


def written(home):
    """Every file and link below `home`, as sorted relative POSIX paths."""
    found = []
    for folder, folders, files in os.walk(home):
        links = [name for name in folders if (Path(folder) / name).is_symlink()]
        found += [(Path(folder) / name).relative_to(home).as_posix() for name in (*files, *links)]
    return sorted(found)


def verify(home, *, unpacked=(), system=None):
    """Number of files per registered place; any other file is an error that names it."""
    system = system or platform.system()
    places = REGISTERED[system]
    same = str.lower if system == 'Windows' else str  # Windows paths ignore case
    counts, strangers = {}, [str(path) for path in sorted(unpacked)]
    for name in written(home):
        place = next((place for place in places if same(name).startswith(same(place) + '/')), None)
        if place:
            counts[place] = counts.get(place, 0) + 1
        else:
            strangers.append('~/' + name)
    check(not strangers, f'{len(strangers)} unregistered files outside the managed folder on {system}: '
          + '; '.join(strangers[:20]) + '. Registered places: ' + ', '.join('~/' + place for place in places)
          + '. Keep them in the managed folder, or document them and register them in scripts/home_writes.py')
    return counts
