"""Content releases: files a released game downloads, which installed apps they fit, and who gets which version."""

from .qa_smoke import SCHEMA, SHA256, closed

RELEASE = "grea-content-release/1"
CHANNEL = "grea-content-channel/1"
RELEASE_FILE = "content-release.schema.json"
CHANNEL_FILE = "content-channel.schema.json"
PLATFORMS = ("android", "ios")
NAME = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
# Shares are whole hundredths of a percent, so every program computes with the same integers.
WHOLE = 10_000

_TEXT = {"type": "string", "minLength": 1}
_COUNT = {"type": "integer", "minimum": 0}
_VERSION = {"type": "string", "pattern": NAME}
_BUILD = {"type": "integer", "minimum": 1}
_LAST = {"type": ["integer", "null"], "minimum": 1}

# Written once by content-publish and never changed.
RELEASE_DOCUMENT = {
    "$schema": SCHEMA,
    "title": RELEASE,
    **closed(
        ["contract", "version", "platform", "createdUtc", "unity", "app", "minBuild", "maxBuild", "code", "contentSha256", "bytes", "files"],
        contract={"const": RELEASE}, version=_VERSION, platform={"enum": list(PLATFORMS)}, createdUtc=_TEXT, unity=_TEXT,
        # The installed apps that can load this content: the id, and the range of their build numbers. null: no upper end.
        app=_TEXT, minBuild=_BUILD, maxBuild=_LAST,
        # Content refers to the scripts inside the installed app. "same": the project's code is the code of that app.
        code=closed(["state", "changed", "reason"], state={"enum": ["same", "accepted"]}, changed={"type": "array", "items": _TEXT},
                    reason={"type": ["string", "null"]}),
        contentSha256=SHA256, bytes=_COUNT,
        files={"type": "array", "minItems": 1, "items": closed(["path", "bytes", "sha256"], path=_TEXT, bytes=_COUNT, sha256=SHA256)},
    ),
}

_ENTRY = dict(version=_VERSION, minBuild=_BUILD, maxBuild=_LAST)
# The only file that changes. The game reads it at every start, so it stays small; the history is kept beside it.
CHANNEL_DOCUMENT = {
    "$schema": SCHEMA,
    "title": CHANNEL,
    **closed(
        ["contract", "platform", "channel", "revision", "updatedUtc", "current", "candidate", "previous", "withdrawn"],
        contract={"const": CHANNEL}, platform={"enum": list(PLATFORMS)}, channel=_VERSION, revision=_BUILD, updatedUtc=_TEXT,
        current=closed(list(_ENTRY), **_ENTRY),
        # share: hundredths of a percent of the installs. An install belongs to it when the first 4 bytes of
        # SHA-256("<version>:<install id>"), read as a big-endian number, modulo 10000 are below the share.
        candidate={"oneOf": [{"type": "null"}, closed([*_ENTRY, "share"], **_ENTRY, share={"type": "integer", "minimum": 1, "maximum": WHOLE - 1})]},
        # Versions that were current before, newest first: where a rollback can go.
        previous={"type": "array", "items": closed(list(_ENTRY), **_ENTRY)},
        # Versions taken back. They are never handed out again; corrected content needs a new version.
        withdrawn={"type": "array", "items": _VERSION, "uniqueItems": True},
    ),
}


def documents():
    return {RELEASE_FILE: RELEASE_DOCUMENT, CHANNEL_FILE: CHANNEL_DOCUMENT}
