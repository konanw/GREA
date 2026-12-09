"""Pin bodyless original members separately from restored executable bodies."""
import re


def validate(metadata, dump, script):
    rows=script.get('abstractDeclarations', [])
    if not isinstance(rows,list)or len(rows)>4096 or any(type(r.get('metadataMethodIndex'))is not int for r in rows)or len({r['metadataMethodIndex']for r in rows})!=len(rows):
        raise ValueError('Distinct bounded abstract declaration selections required')
    if not rows:return
    owner=metadata['types'][script['typeIndex']]
    if metadata['qualifiedNames'][owner['index']]!=script['type']:
        raise ValueError('Abstract declaration source owner differs')
    blocks=[b for b in re.split(r'^// Namespace: ',dump,flags=re.M)[1:]if re.search(r'// TypeDefIndex: '+str(owner['index'])+r'$',b,re.M)]
    if len(blocks)!=1:raise ValueError('Unique abstract source declaration block required')
    signatures=re.findall(r'// RVA: (?:0x[\dA-Fa-f]+|-1)[^\n]*\n\s*([^\n]+)',blocks[0])
    if len(signatures)!=owner['methodCount']:raise ValueError('Abstract owner declaration count differs')
    for row in rows:
        index=row['metadataMethodIndex'];ordinal=index-owner['methodStart']
        if not 0<=ordinal<owner['methodCount']:raise ValueError('Abstract method outside source owner')
        m=metadata['methods'][index];sig=signatures[ordinal].strip()
        if not m['flags']&0x400 or row['token']!=m['token']or row['signature']!=sig or not sig.endswith(';')or row.get('typeIndex',owner['index'])!=owner['index']or row.get('type',script['type'])!=script['type']:
            raise ValueError('Abstract declaration source identity differs')
        if not re.search(r'\babstract\b',sig)or m['name']+'('not in sig:
            raise ValueError('Abstract source name or flag differs')
