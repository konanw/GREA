"""Prepare complete, source-indexed provider API expectations without loading source code."""
import re

from grea.recovery.code.wasm.unity_method_overlay import declaration_method_name, declarations, native_signature, owner_names, metadata_display_name


def expectations(metadata, dump, hosts, metadata_raw=None):
    selected = owner_names(metadata['types'], [h['typeIndex'] for h in hosts])
    # Reuse the metadata/dump owner checks; include abstract/unaddressed methods
    # below rather than dropping declarations without a WASM body.
    declarations(dump, selected)
    blocks = {}
    for block in re.split(r'^// Namespace: ', dump, flags=re.M)[1:]:
        match = re.search(r'// TypeDefIndex: (\d+)\s*$', block, re.M)
        if match and int(match[1]) in selected:
            index = int(match[1])
            if index in blocks:
                raise ValueError('Duplicate provider dump type')
            blocks[index] = re.findall(r'// RVA: (?:0x[\dA-Fa-f]+|-1)[^\n]*\n\s*([^\n]+)', block)
    rows = []
    by_value={r['byvalTypeIndex']:r for r in metadata['types']}
    for host in hosts:
        index = host['typeIndex']
        owner = '.'.join(filter(None, selected[index]))
        t = metadata['types'][index]
        signatures = blocks.get(index, [])
        if len(signatures) != t['methodCount']:
            raise ValueError('Incomplete provider method declarations: ' + owner)
        for ordinal, signature in enumerate(signatures):
            method = metadata['methods'][t['methodStart'] + ordinal]
            if method['declaringType'] != index or declaration_method_name(signature) != method['name']:
                raise ValueError('Provider declaration disagrees with metadata: ' + signature)
            row = dict(index=method['index'], token=method['token'], owner=owner,
                       source=host['source'], signature=signature.strip(),
                       sourceFlags=method['flags'], preparation='ready')
            try:
                normalized = re.sub(r';\s*$', ' { }', signature.strip())
                native = native_signature(dict(guid='', type=owner),
                                          dict(signature=normalized, metadataMethodIndex=method['index']))
                if method['genericContainerIndex'] >= 0:
                    generic = re.fullmatch(r'(.+)<([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)>', native['name'])
                    if not generic:
                        raise ValueError('Unsupported generic provider declaration')
                    native.update(name=generic[1], genericArity=len(generic[2].split(',')))
                    if metadata_raw is not None:
                        from grea.recovery.code.wasm.generic_declarations import displayed_parameters
                        try:
                            parameters = displayed_parameters(metadata_raw, method, metadata)
                            if [p['name'] for p in parameters] != [n.strip() for n in generic[2].split(',')]:
                                raise ValueError('Generic declaration names disagree with metadata')
                            native.update(genericConstraintsKnown=True, genericParameters=parameters)
                        except ValueError as error:
                            native.update(genericConstraintsKnown=False, genericConstraintReason=str(error))
                if len(native['parameters']) != method['parameterCount']:
                    raise ValueError('Provider parameter count disagrees with metadata')
                if native['isStatic'] != bool(method['flags'] & 0x10):
                    raise ValueError('Provider static modifier disagrees with metadata')
                row.update(native)
            except ValueError as error:
                row.update(preparation='unsupported', reason=str(error))
            # Reflection requires '+' between nested TypeDefs, not display '.'.
            # The chain is checked by owner_names; no same-name/global fallback.
            chain=[]; current=t
            while True:
                chain.append(metadata_display_name(current['name']))
                if current['declaringIl2CppTypeIndex']==-1:break
                current=by_value[current['declaringIl2CppTypeIndex']]
            row['owner']='.'.join(filter(None,(current['namespace'],'+'.join(reversed(chain)))))
            if 'targetAssembly'in host:row['targetAssembly']=host['targetAssembly']
            rows.append(row)
    return dict(schemaVersion=1, methods=rows, semantics='declaration-shape-only; supported source generic constraints retained for native comparison, unresolved constraints explicitly unknown; behavior not verified')
