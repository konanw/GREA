"""Official runtime MonoScript declaration families for additive Unity intake."""

UGUI_FAMILIES = (
    ('UnityEngine.UI.', 'UnityEngine.UI', 'Runtime/'),
    ('TMPro.', 'Unity.TextMeshPro', 'Runtime/TMP/'),
)


def package_script_schema():
    """Shared fragment; caller supplies the existing GUID/hash/int64 definitions."""
    return {
        'type': 'object', 'additionalProperties': False,
        'required': ['target', 'guid', 'type', 'assembly', 'localId', 'name', 'packageName',
                     'packageVersion', 'packageSource', 'packageJsonSha256', 'sha256', 'metaSha256', 'reason'],
        'properties': {
            'target': {'type': 'string', 'pattern': r'^Packages/com\.unity\.ugui/Runtime/.+\.[cC][sS]$'},
            'guid': {'$ref': '#/$defs/guid'},
            'type': {'type': 'string', 'pattern': r'^(?:UnityEngine\.UI|TMPro)\..+$'},
            'assembly': {'enum': [row[1] for row in UGUI_FAMILIES]},
            'localId': {'$ref': '#/$defs/nonzeroInt64'}, 'name': {'type': 'string'},
            'packageName': {'const': 'com.unity.ugui'},
            'packageVersion': {'type': 'string', 'pattern': r'^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*))*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$'},
            'packageSource': {'enum': ['registry', 'builtin']},
            'packageJsonSha256': {'$ref': '#/$defs/sha256'},
            'sha256': {'$ref': '#/$defs/sha256'}, 'metaSha256': {'$ref': '#/$defs/sha256'},
            'reason': {'type': 'string', 'minLength': 1},
        },
        'oneOf': [
            {'properties': {'type': {'pattern': r'^UnityEngine\.UI\..+$'}, 'assembly': {'const': 'UnityEngine.UI'},
                            'target': {'pattern': r'^Packages/com\.unity\.ugui/Runtime/(?!TMP/).+\.[cC][sS]$'}}},
            {'properties': {'type': {'pattern': r'^TMPro\..+$'}, 'assembly': {'const': 'Unity.TextMeshPro'},
                            'target': {'pattern': r'^Packages/com\.unity\.ugui/Runtime/TMP/.+\.[cC][sS]$'}}},
        ],
        'description': 'Runtime validation also checks path canonicality and cross-record path/GUID uniqueness.',
    }
