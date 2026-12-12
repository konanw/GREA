from grea.recovery.normalize import component_ir


def layout(**fields):
    row, gaps = component_ir('asset', 3, {'__type__': 'cc.Layout', 'node': {'__id__': 0}, '_N$layoutType': 1, '_resize': 1, **fields})
    return row, gaps


def test_the_serialized_affected_by_scale_alias_is_read():
    # Creator 2.4 serializes the property as _N$affectedByScale; ignoring it lays scaled-out (scale 0) children out
    # at full width and moves the following children off screen.
    row, gaps = layout(**{'_N$affectedByScale': True})
    assert row['affectedByScale'] is True
    assert not any('affectedByScale' in gap for gap in gaps)


def test_the_plain_field_and_the_default_still_apply():
    assert layout(_affectedByScale=True)[0]['affectedByScale'] is True
    assert layout()[0]['affectedByScale'] is False
