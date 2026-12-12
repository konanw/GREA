"""The merged-location recheck keeps the integer frame-word retry of the main lowering loop."""
import grea.recovery.code.wasm.wasm_state_ir as ir


def _options(**extra):
    return dict(object_abi=True, packed_frame_words={4}, frame_hints=[1], **extra)


def test_recheck_restarts_with_integer_backed_words(monkeypatch):
    seen = []

    def fake(body, fields, parameters, result, options, initial_types=None):
        seen.append(set(options['packed_frame_words']))
        assert options['prove_location_choices'] and not options['distribute_loads']
        if len(seen) == 1:
            options['frame_hints'].append(2)  # a failed attempt must not leak hints into the next one
            raise ir._RetryFrameWords({8, 12})
        assert options['frame_hints'] == [1]
        return dict(kind='typed-object-ir', blockers=[])

    monkeypatch.setattr(ir, '_lower_with_definition_webs', fake)
    lifted = ir._lower_location_proof(b'', {}, [], None, _options())
    assert lifted['kind'] == 'typed-object-ir'
    assert seen == [{4}, {4, 8, 12}]


def test_recheck_gives_up_without_new_words_or_on_refusal(monkeypatch):
    monkeypatch.setattr(ir, '_lower_with_definition_webs',
                        lambda *a, **k: (_ for _ in ()).throw(ir._RetryFrameWords({4})))
    assert ir._lower_location_proof(b'', {}, [], None, _options()) is None

    monkeypatch.setattr(ir, '_lower_with_definition_webs',
                        lambda *a, **k: (_ for _ in ()).throw(ValueError('Object IR local merge lacks managed type')))
    assert ir._lower_location_proof(b'', {}, [], None, _options()) is None
