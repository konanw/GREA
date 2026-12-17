"""Exported Unity projects carry the standard game framework packages."""
import json

from grea.recovery.targets import unity


def test_exports_embed_the_framework_packages_with_their_meta_files(tmp_path):
    unity.embed_framework(tmp_path)
    for name in unity.FRAMEWORK_PACKAGES:
        package = tmp_path / 'Packages' / name
        assert json.loads((package / 'package.json').read_text())['name'] == name
        sources = [p for p in package.rglob('*') if p.is_file() and p.suffix != '.meta']
        # Unity keeps the identities the framework ships; every asset brings its meta file.
        assert sources and all(p.with_name(p.name + '.meta').is_file() for p in sources)
    assert (tmp_path / 'Packages/com.grea.framework/Runtime/Game/Contracts/EventBus.cs').is_file()
    # One framework package; its editor part, which needs URP, compiles only in projects that have it.
    assert sorted(p.name for p in (tmp_path / 'Packages').iterdir() if p.is_dir()) == ['com.grea.framework']
    editor = json.loads((tmp_path / 'Packages/com.grea.framework/Editor/Grea.Editor.asmdef').read_text())
    assert 'GREA_URP' in editor['defineConstraints'] and editor['versionDefines'][0]['define'] == 'GREA_URP'


def test_exports_leave_out_the_framework_test_assemblies(tmp_path):
    # Game projects have no Unity Test Framework; NUnit-based framework tests would stop script compilation.
    unity.embed_framework(tmp_path)
    package = tmp_path / 'Packages/com.grea.framework'
    assert not (package / 'Tests').exists() and not (package / 'Tests.meta').exists()
    assert not [p for p in package.rglob('*.asmdef') if 'TestAssemblies' in p.read_text()]
