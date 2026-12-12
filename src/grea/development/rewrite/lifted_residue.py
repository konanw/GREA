"""Find machine-lifted code in a scoped or whole source tree without a Unity import."""
import json
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

from .source_inventory import scope_path, source_tree, within

# Include generated helper name families, using stable stems rather than per-project hashes or offsets.
DEFAULT_PATTERNS = (
    r'\bgreaStateValue\d+\b',
    r'\bgreaAlias\d+\b',
    r'\bgreaPhi\d+\b',
    r'\bGreaGap\b',
    r'\bGreaInstanceField\d*\b',
    r'\bGreaWasmFloat32\b',
    r'\brecoveredBacking_',
    r'GREA unrecovered source method\b',
    r'\bGrea\s*\.\s*@?Recovery\b',
    r'\bGreaGapException\b',
    r'\bGreaLookupReader\d+\b',
    r'\b(?:GreaStartupLoader|GreaBundleResolver|LocalRoutes)\b',
    r'\bSource(?:StringQueries|ScreenQuery|Options|HostCalls|CallbackSlot)[0-9a-f]+\b',
)


def rules(item, settings=None):
    if not isinstance(item, dict):
        raise ValueError('Lifted residue rules need a JSON object')
    default = (settings or {}).get('liftedResiduePatterns', list(DEFAULT_PATTERNS))
    patterns = item.get('liftedResiduePatterns', default)
    if (not isinstance(patterns, list) or not patterns
            or any(not isinstance(pattern, str) or not pattern.strip() for pattern in patterns)
            or len(set(patterns)) != len(patterns)):
        raise ValueError('liftedResiduePatterns must be a non-empty list of unique regular expressions')
    try:
        compiled = [re.compile(p) for p in patterns]
    except re.error as error:
        raise ValueError(f'Invalid liftedResiduePatterns expression: {error}') from error
    exceptions = item.get('liftedResidueAllowed', [])
    if not isinstance(exceptions, list):
        raise ValueError('liftedResidueAllowed must be a list of {path, pattern, reason}')
    allowed = []
    for entry in exceptions:
        if (not isinstance(entry, dict) or set(entry) != {'path', 'pattern', 'reason'}
                or entry['pattern'] not in patterns or not isinstance(entry['reason'], str) or not entry['reason'].strip()):
            raise ValueError('Each liftedResidueAllowed entry needs a path, an active pattern and a non-empty reason')
        allowed.append(dict(entry, path=scope_path(entry['path'])))
    return compiled, allowed


def inspect(project, *, scopes=(), config=None, settings=None, report_path=None):
    started = time.monotonic()
    patterns, allowed = rules({} if config is None else config, settings)
    scopes = tuple(scope_path(p) for p in scopes)
    root, scripts, _, _ = source_tree(project)
    counts, assemblies = Counter(), {}
    matches = allowed_matches = 0
    examples = []
    exceptions = [dict(entry, matches=0) for entry in allowed]
    for path, name in scripts:
        rel = path.relative_to(root).as_posix()
        if not within(rel, scopes):
            continue
        entry = assemblies.setdefault(name, dict(name=name, files=0, lines=0, matches=0,
                                                  allowedMatches=0, matchedFiles=0, topFiles=[]))
        entry['files'] += 1
        text = path.read_text(encoding='utf-8-sig', errors='replace')
        entry['lines'] += text.count('\n') + bool(text and not text.endswith('\n'))
        exemptions = defaultdict(list)
        for exception in exceptions:
            if within(rel, (exception['path'],)):
                exemptions[exception['pattern']].append(exception)
        file_matches = 0
        for rule in patterns:
            pattern = rule.pattern
            for match in rule.finditer(text):
                if pattern in exemptions:
                    for exception in exemptions[pattern]:
                        exception['matches'] += 1
                    entry['allowedMatches'] += 1
                    allowed_matches += 1
                    continue
                file_matches += 1
                counts[pattern] += 1
                if len(examples) < 30:
                    examples.append(dict(path=rel, line=text.count('\n', 0, match.start()) + 1,
                                         pattern=pattern, text=match[0][:160]))
        if file_matches:
            entry['matches'] += file_matches
            entry['matchedFiles'] += 1
            entry['topFiles'].append(dict(path=rel, matches=file_matches))
            matches += file_matches
    for entry in assemblies.values():
        entry['topFiles'] = sorted(entry['topFiles'], key=lambda f: (-f['matches'], f['path']))[:5]
    result = dict(status='partial' if matches else 'ok', root=str(root), scopes=list(scopes),
                  files=sum(a['files'] for a in assemblies.values()), lines=sum(a['lines'] for a in assemblies.values()),
                  matches=matches, matchedFiles=sum(a['matchedFiles'] for a in assemblies.values()),
                  allowedMatches=allowed_matches, exceptions=exceptions, examples=examples,
                  patterns=[dict(pattern=p.pattern, matches=counts[p.pattern]) for p in patterns],
                  assemblies=sorted(assemblies.values(), key=lambda a: a['name']),
                  seconds=round(time.monotonic() - started, 3))
    if report_path:
        result['report'] = str(report_path)
        Path(report_path).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline="\n")
    return result
