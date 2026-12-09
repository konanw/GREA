"""Exact source-span exclusions for whole-source draft export, never name guesses."""
from grea.recovery.io import safe, read, load, sha
from grea.recovery.sources.compiled import fail


class DraftScope:
    def __init__(self, source_raw, manifest=None):
        self.path = safe(manifest) if manifest else None
        self.ranges = []
        self.report = None
        if not manifest:
            return
        raw = read(self.path)
        spec = load(raw)
        if spec.get('schemaVersion') != 1 or spec.get('sourceSha256') != sha(source_raw):
            fail('CODE_DRAFT_SCOPE_IDENTITY', str(manifest), 'Scope must pin the exact complete source')
        rows = spec.get('excludedSpans')
        if not isinstance(rows, list) or len(rows) > 10000:
            fail('CODE_DRAFT_SCOPE_INPUT', '$', 'Expected at most 10000 exact exclusion spans')
        for row in rows:
            span = row.get('sourceBytes', {})
            a, b = span.get('start'), span.get('end')
            if (type(a) is not int or type(b) is not int or not 0 <= a < b <= len(source_raw)
                    or row.get('sha256') != sha(source_raw[a:b]) or not isinstance(row.get('reason'), str)
                    or not row['reason'].strip()):
                fail('CODE_DRAFT_SCOPE_IDENTITY', '$', 'Exclusion requires verified bytes/SHA and an explicit reason')
            self.ranges.append(dict(row))
        self.ranges.sort(key=lambda r: r['sourceBytes']['start'])
        if any(a['sourceBytes']['end'] > b['sourceBytes']['start'] for a, b in zip(self.ranges, self.ranges[1:])):
            fail('CODE_DRAFT_SCOPE_OVERLAP', '$', 'Exclusion spans must be disjoint')
        self.report = dict(manifestSha256=sha(raw), sourceSha256=sha(source_raw),
                           excludedSpans=self.ranges, excludedFunctions=[], excludedFields=[],
                           originalGraphSummary=None, originalFooter=None,
                           boundary='Caller-reviewed source bytes only. Unknown library identity remains in scope. No source execution.')

    def reason(self, row):
        span = row.get('sourceBytes') or {}
        a, b = span.get('start'), span.get('end')
        if type(a) is not int or type(b) is not int:
            return None
        for r in self.ranges:
            x, y = r['sourceBytes']['start'], r['sourceBytes']['end']
            if x >= b:
                break
            if a >= x and b <= y:
                return r['reason']
            if a < y and b > x:
                # Wrappers are represented by their nested independent rows, not
                # exported with an excluded engine/minigame hidden in their body.
                if a <= x and b >= y:
                    return 'container_with_excluded_descendants'
                fail('CODE_DRAFT_SCOPE_CROSSING', str(row.get('id')), 'Exclusion cuts through a declaration')
        return None

    def module_parts(self, statement):
        """Split only sequential syntax at reviewed exclusion boundaries.

        A selected child module is a reference, not a copied body: its own
        statements must pass this same filter. Unknown mixed control flow is
        explicitly blocked. No excluded function is emitted as a placeholder.
        """
        kept, excluded, blocked = [], [], []

        def visit(node, wrapper=None):
            a, b = node['start'], node['end']
            hits = [r for r in self.ranges
                    if r['sourceBytes']['start'] < b and r['sourceBytes']['end'] > a]
            full = next((r for r in hits if r['sourceBytes']['start'] <= a
                         and r['sourceBytes']['end'] >= b), None)
            evidence = dict(sourceBytes=dict(start=a, end=b), astType=node['type'])
            if full:
                excluded.append(dict(evidence, reason=full['reason']))
                return
            kind = node['type']
            if not hits or kind == 'SourceModuleFunctionReference':
                kept.append(wrapper(node) if wrapper else node)
                return
            expression = lambda n: dict(type='ExpressionStatement', start=n['start'], end=n['end'], expression=n)
            if kind == 'ExpressionStatement':
                visit(node['expression'], expression)
            elif kind == 'SequenceExpression':
                for child in node['expressions']:
                    visit(child, expression)
            elif kind == 'VariableDeclaration' and node.get('kind') == 'var':
                for child in node['declarations']:
                    visit(child, lambda n: dict(type='VariableDeclaration', kind='var',
                          start=n['start'], end=n['end'], declarations=[n]))
            elif kind == 'UnaryExpression' and node.get('operator') in ('!', 'void') and node.get('argument', {}).get('type') == 'CallExpression':
                # An immediately invoked selected child keeps its own filtered
                # body. Do not generalize this to arbitrary nested expressions.
                call = node['argument']
                if call.get('callee', {}).get('type') == 'SourceModuleFunctionReference' and not any(
                        any(r['sourceBytes']['start'] < arg['end'] and r['sourceBytes']['end'] > arg['start'] for r in hits)
                        for arg in call.get('arguments', [])):
                    kept.append(wrapper(node) if wrapper else node)
                else:
                    blocked.append(dict(evidence, reason='mixed_exclusion_control_flow'))
            elif kind == 'CallExpression' and node.get('callee', {}).get('type') == 'SourceModuleFunctionReference' and not any(
                    any(r['sourceBytes']['start'] < arg['end'] and r['sourceBytes']['end'] > arg['start'] for r in hits)
                    for arg in node.get('arguments', [])):
                kept.append(wrapper(node) if wrapper else node)
            else:
                blocked.append(dict(evidence, reason='mixed_exclusion_control_flow'))

        visit(statement)
        # The producer uses this source order for both kept operations and
        # explicit failure positions; exclusions remain separate evidence.
        return dict(parts=kept, excluded=excluded, blocked=blocked)

    def records(self, stream):
        if self.report is None:
            yield from stream
            return
        kept_functions = kept_indexed = kept_fields = 0
        for original in stream:
            row = dict(original)
            kind = row.get('record')
            if kind == 'header':
                self.report['originalGraphSummary'] = dict(row.get('summary', {}))
                if 'draftDeclarations' not in row:
                    fail('CODE_DRAFT_SCOPE_HEADER', '$', 'Complete declaration inventory required for scoped export')
                row['classes'] = [c for c in row['classes'] if not self.reason(c)]
                row['draftDeclarations'] = [d for d in row['draftDeclarations'] if not self.reason(d)]
                row['draftFields'] = [d for d in row.get('draftFields', []) if not self.reason(d)]
                row['draftProperties'] = [d for d in row.get('draftProperties', []) if not self.reason(d)]
                row['draftBindingAliases'] = [d for d in row.get('draftBindingAliases', []) if not self.reason(d)]
                row['summary'] = dict(row['summary'], methods=sum(d.get('kind') == 'indexed_method' for d in row['draftDeclarations']))
            elif kind in ('function', 'field'):
                declaration = row['method'] if kind == 'function' else row['field']
                reason = self.reason(declaration)
                if reason:
                    if reason == 'container_with_excluded_descendants' and row.get('kind') == 'indexed_method':
                        fail('CODE_DRAFT_SCOPE_CROSSING', declaration['id'], 'Indexed business method contains an excluded span; review scope')
                    item = {k: declaration.get(k) for k in ('id', 'name', 'sourceBytes', 'sourceSha256')}
                    item.update(reason=reason, kind=row.get('kind', 'field'))
                    self.report['excludedFunctions' if kind == 'function' else 'excludedFields'].append(item)
                    continue
                if kind == 'function':
                    kept_functions += 1
                    kept_indexed += row.get('kind') == 'indexed_method'
                else:
                    kept_fields += 1
            elif kind == 'footer':
                self.report['originalFooter'] = dict(row)
                row.update(functionsEmitted=kept_functions, indexedMethods=kept_indexed, staticFields=kept_fields)
            yield row
