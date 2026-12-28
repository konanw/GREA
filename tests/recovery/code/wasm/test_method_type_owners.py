from pathlib import Path

import pytest

from grea.recovery.code.wasm.method_type_owners import ordinary_types, validate


def fixture(tmp_path):
    project = tmp_path/'Unity'
    root = project/'Assets/Game/Scripts/Recovered.123456789abc.GameBase'
    root.mkdir(parents=True)
    asm = root/'GameBase.asmdef'
    asm.write_text('{"name":"Recovered.123456789abc.GameBase"}')
    script = root/'SampleGame/ItemPlaces.cs'
    rows = [dict(asset=str(script.relative_to(project)), type='SampleGame.ItemPlaces', create=True)]
    replacements = {script: b'namespace SampleGame { public class ItemPlaces {} }'}
    return project, root, asm, rows, replacements


@pytest.mark.parametrize('declaration', [
    'namespace SampleGame { public class ItemPlaces {} }',
    'namespace SampleGame; public class ItemPlaces {}',
])
def test_rejects_type_in_differently_named_support_file(tmp_path, declaration):
    project, root, asm, rows, replacements = fixture(tmp_path)
    (root/'LoopSupport.cs').write_text(declaration)
    with pytest.raises(ValueError, match='already declared.*ItemPlaces.*LoopSupport'):
        validate(project, rows, replacements, [asm])
    assert not (project/rows[0]['asset']).exists()


def test_reviewed_companion_revision_removes_old_type_before_check(tmp_path):
    project, root, asm, rows, replacements = fixture(tmp_path)
    support = root/'LoopSupport.cs'
    support.write_text('namespace SampleGame { class ItemPlaces {} class ItemPool {} }')
    replacements[support] = b'namespace SampleGame { class ItemPool {} }'
    validate(project, rows, replacements, [asm])
    assert 'ItemPlaces' in support.read_text()  # validation is read-only


def test_other_namespace_generic_nested_and_literals_not_collisions(tmp_path):
    project, root, asm, rows, replacements = fixture(tmp_path)
    (root/'Support.cs').write_text('''
        // namespace SampleGame { class ItemPlaces {} }
        namespace Other { class ItemPlaces {} }
        namespace SampleGame { class ItemPlaces<T> {} class Parent { class ItemPlaces {} }
          class Text { string s = "namespace SampleGame { class ItemPlaces {} }"; } }
    ''')
    validate(project, rows, replacements, [asm])


@pytest.mark.parametrize('suffix', ['asmdef', 'asmref'])
def test_other_compilation_boundary_is_not_a_collision(tmp_path, suffix):
    project, root, asm, rows, replacements = fixture(tmp_path)
    other = root/'Other';other.mkdir()
    (other/('Other.'+suffix)).write_text('{}')
    (other/'Support.cs').write_text('namespace SampleGame { class ItemPlaces {} }')
    validate(project, rows, replacements, [asm])


def test_new_companion_also_participates_in_prospective_tree(tmp_path):
    project, root, asm, rows, replacements = fixture(tmp_path)
    replacements[root/'NewSupport.cs'] = b'namespace SampleGame { class ItemPlaces {} }'
    with pytest.raises(ValueError, match='already declared'):
        validate(project, rows, replacements, [asm])


def test_partial_and_conditional_types_remain_native_validation_scope():
    assert ordinary_types(b'namespace N { public partial class A {} public class B {} }') == {'N.B'}
    assert ordinary_types(b'#if TARGET\nnamespace N { class A {} }\n#endif') == set()
