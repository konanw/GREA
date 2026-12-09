import hashlib
from pathlib import Path
import re

import pytest

from grea.development import legacy_ui_text as ui_text
from grea.kernel.errors import DevelopmentError


def test_builder_and_validator_accept_full_entity_id_and_redact_dto_repr():
    body = "巡逻 issue"
    request = ui_text.build_legacy_ui_text_request(
        "0000000000000047",
        [{"operation": "text", "text": body}, {"operation": "select-all"},
         {"operation": "backspace"}],
    )

    validated = ui_text.validate_legacy_ui_text_request(request, "0000000000000047")

    assert request["expectedEntityId"] == "0000000000000047"
    assert validated.expected_entity_id == "0000000000000047"
    assert validated.request_text_sha256 == hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert "巡逻 issue" not in repr(validated)
    assert validated.actions[1].operation == "select-all"


@pytest.mark.parametrize("entity_id", [0, True, "0", "0000000000000000",
                                        "00000000000000AF", "000000000000000g", "0" * 17])
def test_rejects_invalid_entity_id(entity_id):
    with pytest.raises(DevelopmentError):
        ui_text.build_legacy_ui_text_request(entity_id, [{"operation": "backspace"}])


def test_rejects_request_identity_mismatch_and_unknown_contract_fields():
    request = ui_text.build_legacy_ui_text_request("0000000000000017", [{"operation": "backspace"}])
    with pytest.raises(DevelopmentError):
        ui_text.validate_legacy_ui_text_request(request, "0000000000000018")

    request["untrusted"] = True
    with pytest.raises(DevelopmentError):
        ui_text.validate_legacy_ui_text_request(request, "0000000000000017")


@pytest.mark.parametrize("text", ["", "x" * 257, "line\nbreak", "tab\there", "\x7f", "😀", "\ud800"])
def test_rejects_empty_oversized_control_and_unsupported_unicode(text):
    with pytest.raises(DevelopmentError):
        ui_text.build_legacy_ui_text_request(1, [{"operation": "text", "text": text}])


def test_rejects_aggregate_text_over_limit_and_unknown_or_malformed_actions():
    with pytest.raises(DevelopmentError):
        ui_text.build_legacy_ui_text_request(
            1, [{"operation": "text", "text": "a" * 256}, {"operation": "text", "text": "b" * 256},
                {"operation": "text", "text": "c"}]
        )
    for actions in ([], [{"operation": "click"}], [{"operation": "select-all", "text": "secret"}],
                    [{"operation": "text", "text": "safe", "keyCode": "A"}]):
        with pytest.raises(DevelopmentError):
            ui_text.build_legacy_ui_text_request(1, actions)


def test_receipt_is_redacted_and_binds_event_count_digest_and_field_id():
    request = ui_text.build_legacy_ui_text_request("a000000000000005", [{"operation": "text", "text": "safe"}])
    validated = ui_text.validate_legacy_ui_text_request(request, "a000000000000005")
    receipt = {
        "schemaVersion": 1,
        "contract": "grea-development-legacy-ui-text-receipt/1",
        "backend": ui_text.BACKEND,
        "status": "processed",
        "errorCode": "",
        "processedEventCount": 4,
        "requestTextSha256": validated.request_text_sha256,
        "fieldEntityId": "a000000000000005",
    }

    assert ui_text.validate_legacy_ui_text_receipt(receipt, "a000000000000005", validated.request_text_sha256) == receipt
    assert "safe" not in repr(receipt)
    with pytest.raises(DevelopmentError):
        ui_text.validate_legacy_ui_text_receipt(receipt, "a000000000000005", "0" * 64)
    with pytest.raises(DevelopmentError):
        ui_text.validate_legacy_ui_text_receipt({**receipt, "processedEventCount": -1}, "a000000000000005",
                                                validated.request_text_sha256)


def test_blocked_identity_mismatch_receipt_can_report_the_actual_field_id():
    request = ui_text.build_legacy_ui_text_request("0000000000000012", [{"operation": "backspace"}])
    validated = ui_text.validate_legacy_ui_text_request(request, "0000000000000012")
    receipt = {
        "schemaVersion": 1,
        "contract": "grea-development-legacy-ui-text-receipt/1",
        "backend": ui_text.BACKEND,
        "status": "blocked",
        "errorCode": "ENTITY_IDENTITY_MISMATCH",
        "processedEventCount": 0,
        "requestTextSha256": validated.request_text_sha256,
        "fieldEntityId": "0000000000000013",
    }

    assert ui_text.validate_legacy_ui_text_receipt(receipt, "0000000000000012", validated.request_text_sha256) == receipt


def test_cancelled_receipt_preserves_events_already_processed():
    request = ui_text.build_legacy_ui_text_request("0000000000000004", [{"operation": "text", "text": "abcdef"}])
    validated = ui_text.validate_legacy_ui_text_request(request, "0000000000000004")
    receipt = {
        "schemaVersion": 1,
        "contract": "grea-development-legacy-ui-text-receipt/1",
        "backend": ui_text.BACKEND,
        "status": "blocked",
        "errorCode": "COMMAND_CANCELLED",
        "processedEventCount": 3,
        "requestTextSha256": validated.request_text_sha256,
        "fieldEntityId": "0000000000000004",
    }

    checked = ui_text.validate_legacy_ui_text_receipt(receipt, "0000000000000004", validated.request_text_sha256)
    assert checked["processedEventCount"] == 3
    assert checked["status"] == "blocked"


def test_csharp_helper_checks_cancellation_before_each_event_and_does_not_dispose_event():
    source_path = Path(__file__).resolve().parents[2] / "src/grea/development/targets/GreaDevelopmentLegacyUiText.cs"
    source = source_path.read_text(encoding="utf-8")
    assert "Process(InputField field, string expectedEntityId" in source
    assert "EntityId.ToULong(field.GetEntityId())" in source
    assert 'ToString("x16", CultureInfo.InvariantCulture)' in source
    assert "#if UNITY_6000_6_OR_NEWER" in source
    assert "GetInstanceID()" not in source
    assert "Func<bool> cancelled = null" in source
    assert "COMMAND_CANCELLED" in source
    assert "using (var inputEvent = new Event())" not in source
    assert "field.text" not in source
    for match in re.finditer(r"field\.ProcessEvent\(inputEvent\)", source):
        assert "CheckCancelled(cancelled, receipt)" in source[max(0, match.start() - 240):match.start()]
    new_api_start = source.index("#if UNITY_6000_6_OR_NEWER")
    fallback_start = source.index("#else", new_api_start)
    fallback_end = source.index("#endif", fallback_start)
    assert "GetEntityId" in source[new_api_start:fallback_start]
    assert "return \"\";" in source[fallback_start:fallback_end]
    assert "GetEntityId" not in source[fallback_start:fallback_end]
    assert "EntityId.To" not in source[fallback_start:fallback_end]


def test_unavailable_entity_id_has_explicit_blocked_receipt():
    request = ui_text.build_legacy_ui_text_request("0000000000000020", [{"operation": "backspace"}])
    validated = ui_text.validate_legacy_ui_text_request(request, "0000000000000020")
    receipt = {
        "schemaVersion": 1,
        "contract": "grea-development-legacy-ui-text-receipt/1",
        "backend": ui_text.BACKEND,
        "status": "blocked",
        "errorCode": "ENTITY_ID_UNAVAILABLE",
        "processedEventCount": 0,
        "requestTextSha256": validated.request_text_sha256,
        "fieldEntityId": "",
    }
    assert ui_text.validate_legacy_ui_text_receipt(receipt, "0000000000000020",
                                                   validated.request_text_sha256) == receipt
