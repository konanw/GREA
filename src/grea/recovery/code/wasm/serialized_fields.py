"""Compare native serialized leaves using persistent reference identities."""
import argparse
import itertools
import re

from grea.kernel.io import new_output, safe, write_json
from grea.kernel.output_limits import digest_file


def canonical_rows(path, statistics):
    """TSV columns: asset, localID, propertyPath, propertyType, encoded value.

    ObjectReference parents already contain GUID/localID. Unity's iterator can
    also expose their internal children (including transient m_FileID values).
    Those children are implementation details, not additional serialized fields.
    Never discard a similarly named ordinary integer property.
    """
    seen = set()
    current = None
    previous = None
    references = []
    with path.open(encoding='utf-8', newline='') as stream:
        for line in iter(lambda: stream.readline(1024 * 1024 + 1), ''):
            if len(line) > 1024 * 1024:
                raise ValueError('Native field row exceeds one MiB')
            row = line.rstrip('\r\n').split('\t')
            if len(row) != 5:
                raise ValueError('Expected five native field columns')
            asset, local_id, field, kind, value = row
            if not asset.startswith('Assets/') or any(p in ('', '.', '..') for p in asset.split('/')) or '\\' in asset:
                raise ValueError('Invalid native asset path')
            if not re.fullmatch(r'-?[0-9]+', local_id) or int(local_id) == 0 or not field or not kind:
                raise ValueError('Missing persistent owner or property identity')
            owner = (asset, local_id)
            if owner != current:
                if owner in seen:
                    raise ValueError('Native owner rows must be contiguous')
                seen.add(owner)
                current, previous, references = owner, None, []
            if previous is not None and field <= previous:
                raise ValueError('Native properties must be unique and sorted within each owner')
            previous = field
            statistics['inputRows'] += 1
            if any(field.startswith(prefix + '.') for prefix in references):
                statistics['referenceInternalRows'] += 1
                continue
            if kind == 'ObjectReference':
                if not re.fullmatch(r'(?:[a-f0-9]{32}:-?[0-9]+|null|missing)', value):
                    raise ValueError('Object reference requires persistent GUID/localID, null or missing')
                references.append(field)
            statistics['canonicalRows'] += 1
            yield tuple(row)
    if not seen:
        raise ValueError('Empty native field snapshot')
    statistics['owners'] = len(seen)


def compare(args):
    before, after = safe(args.before), safe(args.after)
    pins = ((before, args.expected_before), (after, args.expected_after))
    for path, expected in pins:
        if path.stat().st_size > 2 * 1024**3 or digest_file(path, max_bytes=2 * 1024**3) != expected:
            raise ValueError('Native snapshot identity or byte budget differs')
    counts = [dict(inputRows=0, referenceInternalRows=0, canonicalRows=0) for _ in pins]
    differences = []
    changed = 0
    numeric_type_changes = 0
    boolean_type_changes = 0
    for left, right in itertools.zip_longest(canonical_rows(before, counts[0]), canonical_rows(after, counts[1])):
        if left != right:
            changed += 1
            # Source schema carriers may store enum fields as integers. Report
            # the exact type transition separately, without declaring equality
            # or allowing other changed fields to disappear behind it.
            if (left is not None and right is not None and left[:3] == right[:3]
                    and left[4] == right[4] and {left[3], right[3]} == {'Integer', 'Enum'}
                    and re.fullmatch(r'-?[0-9]+', left[4])
                    and -(2**31) <= int(left[4]) < 2**31):
                numeric_type_changes += 1
            if (left is not None and right is not None and left[:3] == right[:3]
                    and left[4] == right[4] and {left[3], right[3]} == {'Integer', 'Boolean'}
                    and left[4] in ('0', '1')):
                boolean_type_changes += 1
            if len(differences) < 20:
                differences.append(dict(before=left, after=right))
    for path, expected in pins:
        if digest_file(path, max_bytes=2 * 1024**3) != expected:
            raise ValueError('Native snapshot changed during comparison')
    out = new_output(args.output, [before, after])
    result = dict(status='equal' if changed == 0 else 'different', equal=changed == 0,
                  changedRows=changed, before=counts[0], after=counts[1],
                  beforeSha256=args.expected_before, afterSha256=args.expected_after,
                  firstDifferences=differences,
                  integerEnumTypeChanges=numeric_type_changes,
                  integerBooleanTypeChanges=boolean_type_changes,
                  changedValueOrIdentityRows=changed-numeric_type_changes-boolean_type_changes,
                  storedValuesPreserved=changed==numeric_type_changes+boolean_type_changes,
                  scope='Comparison of supplied native snapshots; no Editor run or gameplay verification')
    write_json(out / 'serialized-fields-comparison.json', result)
    return dict(result, report=str(out / 'serialized-fields-comparison.json'))
