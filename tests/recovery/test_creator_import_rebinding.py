"""Full prefab import: components attached by source binding must rebind on nested instances, not duplicate.

The Unity behaviour itself is checked by the full Editor import; these pin the contracts that import relies on.
"""
import re
from pathlib import Path

TARGETS = Path(__file__).resolve().parents[2] / 'src/grea/recovery/targets'


def test_sort_order_attach_reuses_the_template_component():
    state = (TARGETS / 'CreatorComponentState.cs').read_text()
    line = next(l for l in state.splitlines() if 'type=="cc.SortOrder"' in l and 'return' in l)
    assert 'Ensure<Creator24SortOrder>(go)' in line and 'AddComponent' not in line


def test_binding_attached_components_defer_for_the_same_source_family():
    importer = (TARGETS / 'SourceComponentImporter.cs').read_text()
    attached = re.search(r'static bool IsBindingAttached\(Component component\) =>(.*?);', importer, re.S)[1]
    for native in ('Creator24SortOrder', 'Creator24SortRoot', 'CreatorLabelOutline', 'CreatorAnimationPlayback'):
        assert f'component is {native}' in attached
    assert 'matching.Length==expected && IsBindingAttached(component)' in importer


def test_mask_threshold_default_matches_creator():
    visuals = (TARGETS / 'CreatorComponentVisuals.cs').read_text()
    assert 'Property("alphaThreshold",()=>0.1,' in visuals
    assert 'F(FieldValue(s,"alphaThreshold")??0.1)' in visuals


def test_unity_companion_renderers_follow_their_component():
    importer = (TARGETS / 'SourceComponentImporter.cs').read_text()
    assert 'component is CanvasRenderer renderer' in importer
    assert 'component is ParticleSystemRenderer' in importer and 'GetComponent<ParticleSystem>()' in importer
