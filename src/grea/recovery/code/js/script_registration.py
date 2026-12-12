"""Replace proven registration calls with typed definitions; the host retains late-bound overrides."""

from collections import defaultdict
import re

from .typed_decisions import MODULES, cs_literal, identifier

CATALOG = 'Grea.Runtime.Registration.ScriptCatalog'


def bind(writes, host, registrations):
    adapter = host['valueAdapter']
    # Accept a literal module object or an already-bound module variable, preserving evaluation order.
    obj = re.escape(
        '((dynamic)new '
        + adapter
        + 'Object { { "exports", (object)(((dynamic)new '
        + adapter
        + 'Object {  })) } })'
    )
    obj = '(?:' + obj + r'|__draftBinding_\w+|__sourceModule\.Slot_\w+)'
    recv = re.escape('((' + adapter + '.Global.cc)._RF)')
    call = re.compile(
        r'(?P<receiver>' + recv + r')\.(?:push\((?P<module>' + obj + r'), (?P<uuid>"(?:\\.|[^"\\])*"), '
        r'(?P<name>"(?:\\.|[^"\\])*")\)|(?P<pop>pop\(\)))|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/'
    )
    source = defaultdict(list)
    for r in registrations:
        if (
            r['op'] == 'push'
            and r['argc'] == 3
            and isinstance(r.get('uuid'), str)
            and isinstance(r.get('name'), str)
        ):
            source[cs_literal(r['uuid']), cs_literal(r['name'])].append(r)
    catalog, used, sites = [], set(), []
    profile = 'global::' + host['namespace'] + '.' + host['targetClass']
    for path in sorted(writes):
        if not path.startswith(MODULES) or not path.endswith('.cs'):
            continue
        text = writes[path].decode()
        if '._RF)' not in text:
            continue

        def replace(m):
            if not m['receiver']:
                return m[0]
            receiver = '(object)' + m['receiver']
            if m['pop']:
                sites.append(dict(operation='end', caller=path))
                return profile + '.ResolveFramePop(' + receiver + ').End()'
            rows = source.get((m['uuid'], m['name']), [])
            if len(rows) != 1:
                return m[0]
            row = rows[0]
            name = 'Begin' + identifier(row['name'])
            if name in used:
                name += 'At' + str(row['start'])
            used.add(name)
            catalog.append(
                f'        public static object {name}(Host.FrameDispatch frame, object module) => frame.Begin(module, {m["uuid"]}, {m["name"]});'
            )
            sites.append(
                dict(
                    operation='begin',
                    caller=path,
                    method=name,
                    sourceOffset=row['start'],
                    owner=row['owner'],
                    uuid=row['uuid'],
                    script=row['name'],
                )
            )
            return f'global::{CATALOG}.{name}({profile}.ResolveFramePush({receiver}), (object){m["module"]})'

        writes[path] = call.sub(replace, text).encode()
    # Fragment ordering is verifiable only when the complete source sequence matches, including every push identity.
    if len(sites) == len(registrations) and all(
        (site['operation'] == 'end' and raw['op'] == 'pop')
        or (site['operation'] == 'begin' and site['sourceOffset'] == raw['start'])
        for site, raw in zip(sites, registrations)
    ):
        for site, raw in zip(sites, registrations):
            site.update(sourceOffset=raw['start'], owner=raw['owner'])
    if catalog:
        path = MODULES.removesuffix('Generated/') + 'Registration/ScriptCatalog.cs'
        lines = [
            'using Host = ' + profile.removeprefix('global::') + ';',
            'namespace Grea.Runtime.Registration',
            '{',
            '    public static class ScriptCatalog',
            '    {',
            *catalog,
            '    }',
            '}',
        ]
        writes[path] = ('\n'.join(lines) + '\n').encode()
    return dict(sourceCalls=registrations, calls=sites)
