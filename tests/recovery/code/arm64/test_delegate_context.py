"""A call is not itself evidence that the incoming MethodInfo is dead."""

import pytest

from grea.recovery.code.arm64.player_constructors import unread_delegate_context

from .test_nonnull import evidence


@pytest.mark.parametrize("body,valid", [
    ([0xaa1403e3, 0xd65f03c0], True),                # mov x3, x20
    ([0x34000044, 0xaa1403e3, 0xd65f03c0], False),    # cbz w4 skips the write
    ([0xaa0303e4, 0xaa1403e3, 0xd65f03c0], False),    # read before write
    ([0xd65f03c0], False),
    ([0x14000040], True),                            # tail call to a complete overwrite
    ([0x34000804, 0xd65f03c0], False),                # conditional tail, live fallthrough
])
def test_context_must_be_dead_on_every_return(body, valid):
    bodies = {
        0x1000: [0x94000040, 0xaa0303e4, 0xd65f03c0],  # bl helper, mov x4, x3
        0x1100: body,
        0x1200: [0x52800003, 0xd65f03c0],
    }
    layout, _ = evidence(bodies, {})
    assert unread_delegate_context(layout, 0x1000, False, strict=True) is valid
    layout, _ = evidence(bodies, {}, exceptions=(0x1100,))
    assert not unread_delegate_context(layout, 0x1000, False, strict=True)


@pytest.mark.parametrize("operation,valid", [
    (("fadd", "s9, s8, s9"), True), (("scvtf", "s8, w22"), True),
    (("lsr", "x23, x23, #0x20"), True), (("and", "w21, w21, #1"), True),
    (("csel", "x8, x8, x24, gt"), True), (("and", "w20, w21, #1"), False),
    (("lsr", "x0, x23, #0x20"), False), (("csel", "x20, x8, x24, gt"), False),
])
def test_delegate_preparation_invalidates_modified_alias(monkeypatch, operation, valid):
    from types import SimpleNamespace
    from grea.recovery.code.arm64 import delegate_construction
    from grea.recovery.code.arm64.layout import Gap

    monkeypatch.setattr(delegate_construction, "constructor", lambda *_: "ctor")
    lower = SimpleNamespace(layout=None, pc={0: 0}, targets={0x1000: "ctor"}, noops=(),
                            code=[(0, "bl", "#0x2000"), (4, "mov", "x20, x0"), (8, *operation),
                                  (12, "mov", "x0, x20"), (16, "bl", "#0x1000")])
    if valid:
        assert delegate_construction.constructor_sites(lower, 0, 1) == {16}
    else:
        with pytest.raises(Gap):
            delegate_construction.constructor_sites(lower, 0, 1)
