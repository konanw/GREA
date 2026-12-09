"""Strict request builder for the opt-in Unity uGUI InputField key-event adapter.

This module validates transport data only. It never talks to Unity, reads a
field, or treats a processed key event as an accepted value or submitted form.
"""

from dataclasses import dataclass
import hashlib
import re
import unicodedata

from grea.kernel.errors import fail


BACKEND = "unity-ugui-key-event/1"
CONTRACT = "grea-development-legacy-ui-text-input/1"
MAX_ACTIONS = 64
MAX_TEXT_UNITS = 256
MAX_TOTAL_TEXT_UNITS = 512
ENTITY_ID_PATTERN = re.compile(r"^[0-9a-f]{16}$")


@dataclass(frozen=True, repr=False)
class LegacyUiTextAction:
    operation: str
    text: str = ""

    def __repr__(self):
        if self.operation == "text":
            return "LegacyUiTextAction(operation='text', text=<redacted>)"
        return f"LegacyUiTextAction(operation={self.operation!r})"


@dataclass(frozen=True, repr=False)
class ValidatedLegacyUiTextRequest:
    expected_entity_id: str
    actions: tuple[LegacyUiTextAction, ...]
    request_text_sha256: str

    def __repr__(self):
        return ("ValidatedLegacyUiTextRequest(expected_entity_id="
                f"{self.expected_entity_id!r}, actions={self.actions!r}, "
                f"request_text_sha256={self.request_text_sha256!r})")


def _entity_id(value, location):
    if (not isinstance(value, str) or not ENTITY_ID_PATTERN.fullmatch(value)
            or value == "0000000000000000"):
        fail("LEGACY_UI_TEXT_ENTITY_ID", location,
             "Expected a nonzero 16-digit lowercase hexadecimal Unity EntityId")
    return value


def _validate_text(value, location):
    if not isinstance(value, str) or not value:
        fail("LEGACY_UI_TEXT_TEXT", location, "Text action requires a nonempty string")
    if len(value) > MAX_TEXT_UNITS:
        fail("LEGACY_UI_TEXT_LIMIT", location, f"Text exceeds {MAX_TEXT_UNITS} UTF-16 units")
    for index, character in enumerate(value):
        codepoint = ord(character)
        # UnityEngine.Event.character and uGUI InputField.ProcessEvent are
        # char-based. Supplementary scalars would require surrogate events,
        # which this adapter intentionally does not synthesize.
        if codepoint > 0xFFFF or 0xD800 <= codepoint <= 0xDFFF:
            fail("LEGACY_UI_TEXT_UNICODE", f"{location}[{index}]",
                 "Only non-surrogate BMP characters are supported; IME composition is not supported")
        if unicodedata.category(character) == "Cc":
            fail("LEGACY_UI_TEXT_CONTROL", f"{location}[{index}]", "Control characters are not accepted")
    return value


def _normalise_actions(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ACTIONS:
        fail("LEGACY_UI_TEXT_ACTIONS", "actions", f"Expected 1..{MAX_ACTIONS} actions")
    actions = []
    total_units = 0
    for index, row in enumerate(rows):
        location = f"actions.{index}"
        if not isinstance(row, dict):
            fail("LEGACY_UI_TEXT_ACTION", location, "Each action must be an object")
        operation = row.get("operation")
        if operation == "text":
            if set(row) != {"operation", "text"}:
                fail("LEGACY_UI_TEXT_ACTION", location, "Text action must contain only operation and text")
            text = _validate_text(row["text"], location + ".text")
            total_units += len(text)
            if total_units > MAX_TOTAL_TEXT_UNITS:
                fail("LEGACY_UI_TEXT_LIMIT", location, f"Combined text exceeds {MAX_TOTAL_TEXT_UNITS} UTF-16 units")
            actions.append(LegacyUiTextAction("text", text))
        elif operation in ("select-all", "backspace"):
            if set(row) != {"operation"}:
                fail("LEGACY_UI_TEXT_ACTION", location, "Key action must contain only operation")
            actions.append(LegacyUiTextAction(operation))
        else:
            fail("LEGACY_UI_TEXT_ACTION", location, "Unknown operation; no fallback is available")
    return tuple(actions)


def _text_hash(actions):
    # NUL is forbidden inside text, so it safely distinguishes adjacent text
    # actions without including key actions or field contents.
    text = "\0".join(action.text for action in actions if action.operation == "text")
    return hashlib.sha256(text.encode("utf-8", errors="strict")).hexdigest()


def validate_legacy_ui_text_request(document, expected_entity_id):
    """Validate a closed request and return an immutable, redacted DTO.

    `expected_entity_id` is supplied by the trusted caller, not derived from
    caller text or field contents. It is the full nonzero EntityId encoded as
    exactly 16 lowercase hexadecimal digits.
    """
    expected_entity_id = _entity_id(expected_entity_id, "expectedEntityId")
    keys = {"schemaVersion", "contract", "backend", "expectedEntityId", "actions"}
    if not isinstance(document, dict) or set(document) != keys:
        fail("LEGACY_UI_TEXT_REQUEST", "$", "Request does not match the closed input contract")
    if (type(document["schemaVersion"]) is not int or document["schemaVersion"] != 1
            or document["contract"] != CONTRACT or document["backend"] != BACKEND):
        fail("LEGACY_UI_TEXT_CONTRACT", "$", "Unsupported request contract or backend")
    request_entity_id = _entity_id(document["expectedEntityId"], "expectedEntityId")
    if request_entity_id != expected_entity_id:
        fail("LEGACY_UI_TEXT_ENTITY_MISMATCH", "expectedEntityId",
             "Request EntityId differs from the trusted selected-field identity")
    actions = _normalise_actions(document["actions"])
    return ValidatedLegacyUiTextRequest(request_entity_id, actions, _text_hash(actions))


def build_legacy_ui_text_request(expected_entity_id, actions):
    """Build a strict transport document from action dictionaries.

    The returned document necessarily contains requested text for transport;
    DTO reprs and receipts do not expose that text.
    """
    expected_entity_id = _entity_id(expected_entity_id, "expectedEntityId")
    clean_actions = _normalise_actions(actions)
    document = {
        "schemaVersion": 1,
        "contract": CONTRACT,
        "backend": BACKEND,
        "expectedEntityId": expected_entity_id,
        "actions": [
            ({"operation": "text", "text": action.text}
             if action.operation == "text" else {"operation": action.operation})
            for action in clean_actions
        ],
    }
    # Validate the exact serialized shape before returning it.
    validate_legacy_ui_text_request(document, expected_entity_id)
    return document


def validate_legacy_ui_text_receipt(receipt, expected_entity_id, expected_text_sha256):
    """Validate a redacted receipt; event counts do not mean characters were accepted."""
    expected_entity_id = _entity_id(expected_entity_id, "expectedEntityId")
    keys = {"schemaVersion", "contract", "backend", "status", "errorCode",
            "processedEventCount", "requestTextSha256", "fieldEntityId"}
    if not isinstance(receipt, dict) or set(receipt) != keys:
        fail("LEGACY_UI_TEXT_RECEIPT", "$", "Receipt does not match the closed receipt contract")
    if (type(receipt["schemaVersion"]) is not int or receipt["schemaVersion"] != 1
            or receipt["contract"] != "grea-development-legacy-ui-text-receipt/1"
            or receipt["backend"] != BACKEND):
        fail("LEGACY_UI_TEXT_RECEIPT", "$", "Unsupported receipt contract or backend")
    if receipt["status"] not in ("processed", "blocked"):
        fail("LEGACY_UI_TEXT_RECEIPT", "status", "Unsupported receipt status")
    if (type(receipt["processedEventCount"]) is not int
            or not 0 <= receipt["processedEventCount"] <= MAX_ACTIONS + MAX_TOTAL_TEXT_UNITS):
        fail("LEGACY_UI_TEXT_RECEIPT", "processedEventCount", "Invalid processed event count")
    field_entity_id = receipt["fieldEntityId"]
    if field_entity_id == "" and receipt["status"] == "blocked" and receipt["errorCode"] in (
            "ENTITY_ID_UNAVAILABLE", "FIELD_IDENTITY_MISMATCH"):
        pass
    else:
        field_entity_id = _entity_id(field_entity_id, "fieldEntityId")
        if field_entity_id != expected_entity_id and not (
                receipt["status"] == "blocked" and receipt["errorCode"] == "ENTITY_IDENTITY_MISMATCH"):
            fail("LEGACY_UI_TEXT_RECEIPT", "fieldEntityId", "Receipt field EntityId mismatch")
    if not isinstance(expected_text_sha256, str) or len(expected_text_sha256) != 64:
        fail("LEGACY_UI_TEXT_RECEIPT", "expectedTextSha256", "Expected a SHA-256 digest")
    if receipt["requestTextSha256"] != expected_text_sha256:
        fail("LEGACY_UI_TEXT_RECEIPT", "requestTextSha256", "Receipt text digest mismatch")
    if not isinstance(receipt["errorCode"], str) or len(receipt["errorCode"]) > 64:
        fail("LEGACY_UI_TEXT_RECEIPT", "errorCode", "Invalid error code")
    if receipt["status"] == "processed" and receipt["errorCode"]:
        fail("LEGACY_UI_TEXT_RECEIPT", "errorCode", "Processed receipt cannot carry an error")
    if receipt["status"] == "blocked" and not receipt["errorCode"]:
        fail("LEGACY_UI_TEXT_RECEIPT", "errorCode", "Blocked receipt requires an error code")
    return dict(receipt)
