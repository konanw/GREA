"""Which drawings of a mesh are a glow over the body, and the threshold of cut-out materials."""
from types import SimpleNamespace

import pytest

from grea.recovery.unity.unity_materials import alpha_cutoff, effect_layers


def drawing(texture, mode):
    return [dict(texture=texture and "images/%s.png" % texture, alphaMode=mode)]


BODY = drawing("Hero_robe_01_d", "OPAQUE")


@pytest.mark.parametrize("drawings, layers", [
    ([BODY, drawing("noise_03", "BLEND")], {1}),
    ([drawing("noise_03", "BLEND"), BODY], {0}),
    ([BODY, drawing("Hero_robe_01_d", "BLEND")], {1}),                        # the same picture a second time
    ([BODY, drawing(None, "BLEND")], {1}),
    ([BODY, drawing("noise_03", "BLEND"), drawing("flow_1", "BLEND")], {1, 2}),
    ([BODY, drawing("noise_03", "MASK")], set()),                             # not blended: it may be a real part
    ([BODY, drawing("Hero_robe_02_d", "BLEND")], set()),                      # named after the mesh: a part of it
    ([drawing("noise_03", "BLEND"), drawing("flow_1", "BLEND")], set()),      # no body to be over
    ([BODY], set()),
])
def test_effect_layers(drawings, layers):
    assert effect_layers("Hero_robe_01", drawings) == layers


@pytest.mark.parametrize("floats, cutoff", [([("_Cutoff", 0.25)], 0.25), ([("_Cutoff", 0.0), ("_AlphaCutoff", 0.4)], 0.4), ([], None), ([("_Cutoff", 7)], None)])
def test_alpha_cutoff(floats, cutoff):
    assert alpha_cutoff(SimpleNamespace(m_SavedProperties=SimpleNamespace(m_Floats=floats))) == cutoff
