"""Source-linked, per-invocation module environments and bounded initializer files.

Uses the normal AST renderer; no source evaluator or process-global storage.
"""
from copy import deepcopy

from grea.recovery.code.js.code_draft_completion import has_body_omission
from grea.recovery.code.js.code_draft_render import _Renderer, _identifier, _qualified_identifier
from grea.recovery.io import sha

_FUNCTIONS = {'FunctionDeclaration', 'FunctionExpression', 'ArrowFunctionExpression', 'SourceModuleFunctionReference'}


def _walk(root):
    todo = [root]
    while todo:
        node = todo.pop()
        if isinstance(node, dict):
            yield node
            todo.extend(v for k, v in node.items() if not k.startswith('_draft') and isinstance(v, (dict, list)))
        elif isinstance(node, list):
            todo.extend(node)


def _pattern_bindings(pattern):
    return {n['bindingId'] for n in _walk(pattern) if n.get('type') == 'Identifier' and n.get('bindingId')}


def _declared_bindings(root):
    """Bindings whose storage is declared inside this fragment, at any depth."""
    found = set()
    for node in _walk(root):
        kind = node.get('type')
        if kind == 'VariableDeclarator':
            found |= _pattern_bindings(node.get('id'))
        elif kind in ('FunctionDeclaration', 'FunctionExpression', 'ArrowFunctionExpression', 'SourceModuleFunctionReference', 'ClassDeclaration', 'ClassExpression'):
            found |= _pattern_bindings(node.get('id'))
            for parameter in node.get('params') or []:
                found |= _pattern_bindings(parameter)
        elif kind == 'CatchClause':
            found |= _pattern_bindings(node.get('param'))
    return found


def _own_declarations(statement, *, top=True):
    """Yield storage declarations; reject control flow crossing part calls."""
    todo = [(statement, top)]
    while todo:
        node, direct = todo.pop()
        kind = node.get('type')
        if kind in _FUNCTIONS:
            if kind == 'FunctionDeclaration' or (kind == 'SourceModuleFunctionReference' and node.get('functionType') == 'FunctionDeclaration'):
                if not direct:
                    raise ValueError('Block-scoped function initialization is not a module var')
                yield node['id'], 'function'
            continue
        if kind == 'ReturnStatement' and not direct:
            raise ValueError('Nonterminal module return needs a completion-flow contract')
        if kind == 'VariableDeclaration':
            if node.get('kind') != 'var':
                raise ValueError('Module lexical storage needs a temporal-dead-zone contract')
            for declaration in node['declarations']:
                yield declaration['id'], 'var'
        for value in node.values():
            if isinstance(value, dict) and 'type' in value:
                todo.append((value, False))
            elif isinstance(value, list):
                todo.extend((v, False) for v in value if isinstance(v, dict) and 'type' in v)


class ModuleEnvironment:
    """Consume one statement at a time, sharing typed environment fields."""
    def __init__(self, method, raw, *, class_name, semantic_runtime, planner, scope=None, parent=None, modules=None, chunk_bytes=256*1024):
        if (_qualified_identifier(class_name) != class_name or '.' in class_name
                or _qualified_identifier(semantic_runtime) is None):
            raise ValueError('Module and runtime names must be safe C# identifiers')
        span = method.get('functionBytes') or method.get('sourceBytes') or {}
        a, b = span.get('start'), span.get('end')
        if (type(a) is not int or type(b) is not int or not 0 <= a < b <= len(raw)
                or method.get('sourceSha256') != sha(raw[a:b])):
            raise ValueError('Module requires the complete pinned source function')
        if method.get('astType') not in {'FunctionDeclaration', 'FunctionExpression'} or method.get('async') or method.get('generator'):
            raise ValueError('Module requires an ordinary block-bodied function')
        marker = method.get('id')
        if not isinstance(marker, str) or not marker.startswith(('function@', 'method@')) or not marker.split('@', 1)[1].isdigit():
            raise ValueError('Module needs a static source function identity')
        self.method, self.raw, self.name, self.runtime, self.planner = method, raw, class_name, semantic_runtime, planner
        self.scope, self.parent, self.modules, self.chunk_bytes = scope, parent, modules if modules is not None else {}, chunk_bytes
        self.bindings, names, excluded = {}, {}, []
        for row in method.get('bindings', []):
            if row.get('kind') == 'catch':
                continue  # Catch storage belongs to its source block, not the module invocation.
            if row.get('kind') not in {'parameter', 'var', 'function'}:
                raise ValueError('Module lexical storage needs a temporal-dead-zone contract')
            if scope and any(r['sourceBytes']['start'] <= row['sourceBytes']['start'] and r['sourceBytes']['end'] >= row['sourceBytes']['end'] for r in scope.ranges):
                excluded.append(row)
                continue
            bid, name = row['id'], row['name']
            if name in names and names[name] != bid:
                raise ValueError('Conflicting module declarations require one proven storage identity')
            names[name] = bid
            self.bindings[bid] = dict(bindingId=bid, name=name, kind=row['kind'], sourceBytes=row.get('identifierBytes', row['sourceBytes']),
                                     field='Slot_'+_identifier(name).lstrip('@')+'_'+sha(bid.encode())[:8])
        # A var declared inside an excluded span still owns hoisted storage in
        # this invocation: in-scope code may read or assign it. Its excluded
        # initializer is never emitted, so the slot starts as undefined.
        for row in excluded:
            bid, name = row['id'], row['name']
            if bid in self.bindings or names.get(name, bid) != bid:
                continue
            names[name] = bid
            self.bindings[bid] = dict(bindingId=bid, name=name, kind=row['kind'], sourceBytes=row.get('identifierBytes', row['sourceBytes']),
                                     field='Slot_'+_identifier(name).lstrip('@')+'_'+sha(bid.encode())[:8], excludedDeclaration=True)
        for parameter in method.get('params', []):
            if parameter.get('type') != 'Identifier' or parameter.get('bindingId') not in self.bindings:
                raise ValueError('Module parameters require unambiguous identifier bindings')
        # A module chain rooted directly in the script can only capture script-level declarations.
        self.script_rooted = parent.script_rooted if parent is not None else not method.get('lexicalParentFunctionId')
        self.parts, self.excluded, self.blocked, self.diagnostics, self.embedded, self.chunks = [], [], [], [], [], []
        self.pending, self.pending_bytes, self.next_index = [], 0, 0
        self.usings = {'System', 'System.Collections.Generic'}

    def targets(self, context):
        out = self.parent.targets(context+'.Parent') if self.parent else {}
        out.update({bid:context+'.'+row['field'] for bid, row in self.bindings.items()})
        ident = self.method.get('functionIdentifier')
        if self.method.get('astType') == 'FunctionExpression' and ident and ident.get('bindingId'):
            out[ident['bindingId']] = context+'.FunctionSelf'
        return out

    def _flush(self):
        if self.pending:
            filename = self.name+'.Initializers_'+str(len(self.chunks)).zfill(4)+'.cs'
            self.chunks.append(dict(name=filename, source='public sealed partial class '+self.name+'\n{\n'+'\n'.join(self.pending)+'\n}\n'))
            self.pending, self.pending_bytes = [], 0

    def accept(self, row):
        if row.get('moduleId') != self.method['id'] or row.get('index') != self.next_index:
            raise ValueError('Module part identity or order differs')
        index = self.next_index
        self.next_index += 1
        original = row['ast']
        span = row['sourceBytes'];a,b = span['start'],span['end']
        if (original.get('start') != a or original.get('end') != b or row.get('sourceSha256') != sha(self.raw[a:b])):
            raise ValueError('Module part source bytes differ')
        selected = self.scope.module_parts(original) if self.scope else dict(parts=[original], excluded=[], blocked=[])
        self.excluded.extend(dict(r, partIndex=index, sourceSha256=sha(self.raw[r['sourceBytes']['start']:r['sourceBytes']['end']])) for r in selected['excluded'])
        self.blocked.extend(dict(r, partIndex=index) for r in selected['blocked'])
        fragments = [(p['start'],p,None) for p in selected['parts']]
        fragments += [(r['sourceBytes']['start'],None,r) for r in selected['blocked']]
        for fragment_index, (_, node, failure) in enumerate(sorted(fragments, key=lambda r:r[0])):
            if node:
                for ident, _ in _own_declarations(node):
                    if ident.get('type') != 'Identifier' or ident.get('bindingAmbiguous') or ident.get('bindingId') not in self.bindings:
                        raise ValueError('Module declaration is absent from its storage inventory')
                if node.get('type') == 'ReturnStatement' and index != self.method['statementCount']-1:
                    raise ValueError('Nonterminal module return needs a completion-flow contract')
            self._emit(node, failure, index, fragment_index)

    def _emit(self, statement, failure, index, fragment_index):
        context = '__sourceModule'
        identifiers = {_identifier(n['name']) for n in _walk(statement) if n.get('type') == 'Identifier'} if statement else set()
        while context in identifiers:
            context += '_'
        name = 'Initialize_'+str(index)+'_'+str(fragment_index)
        evidence = failure['sourceBytes'] if failure else dict(start=statement['start'], end=statement['end'])
        is_return = statement is not None and statement.get('type') == 'ReturnStatement'
        hoisted = statement is not None and (statement.get('type') == 'FunctionDeclaration' or statement.get('type') == 'SourceModuleFunctionReference' and statement.get('functionType') == 'FunctionDeclaration')
        filename = self.name+'.Initializers_'+str(len(self.chunks)).zfill(4)+'.cs'
        if failure:
            lines = ['        throw new System.NotImplementedException("Module initialization crosses an excluded source boundary");']
            self.diagnostics.append(dict(code='module_scope_boundary_unresolved', sourceBytes=evidence, message='Mixed source control flow retained for repair; excluded code was not generated.'))
            embedded = []
        else:
            part = deepcopy(statement)
            targets = self.targets(context)
            relevant = {n.get(k) for n in _walk(part) for k in ('bindingId','thisOwnerBindingId','instanceOwnerBindingId','thisAliasOwnerBindingId')}
            targets = {bid:target for bid,target in targets.items() if bid in relevant}
            references = {}
            for node in _walk(part):
                if node.get('type') != 'SourceModuleFunctionReference':continue
                child = self.modules.get(node.get('moduleFunctionId'))
                if child is None or child.parent is not self or child.method['sourceSha256'] != node.get('sourceSha256'):
                    raise ValueError('Selected module reference requires its exact lexical parent and source identity')
                references[child.method['id']] = dict(targetClass=child.name, parentEnvironment=context)
            metadata = dict(name=name, semanticRuntime=self.runtime, environmentBindings=targets,
                            moduleReferences=references, sourceValueEnvironment=True)
            if self.script_rooted:
                metadata['programBindings'] = sorted(b for b in relevant - set(self.targets(context)) - _declared_bindings(part) if isinstance(b, str))
            if part.get('type') == 'SourceModuleFunctionReference' and hoisted:
                ident = part['id']
                part = dict(type='ExpressionStatement', start=part['start'], end=part['end'], expression=dict(type='AssignmentExpression',operator='=',left=ident,right=part,start=part['start'],end=part['end']))
            block = dict(type='BlockStatement', body=[part], start=part['start'], end=part['end'])
            self.planner.annotate(block, metadata)
            renderer = _Renderer(metadata, block, self.raw, self.name)
            renderer._source_receivers.append(context+'.Receiver')
            renderer._source_arguments.append(context+'.Arguments')
            if is_return:
                lines = ['        return '+(renderer.expr(part['argument']) if part.get('argument') else renderer.undefined_value)+';']
            else:
                lines = renderer.function_body(block, 2)
                if has_body_omission(renderer.own_diagnostics()):
                    lines.append('        throw new System.NotImplementedException("Module initializer contains unresolved source statements");')
            self.diagnostics.extend(renderer.diagnostics)
            for flag, using in [('uses_linq','System.Linq'),('uses_tasks','System.Threading.Tasks'),('uses_unity','UnityEngine')]:
                if getattr(renderer, flag):self.usings.add(using)
            embedded = renderer.embedded_functions
        source = '    private static '+('dynamic' if is_return else 'void')+f' {name}({self.name} {context})\n    {{\n'+'\n'.join(lines)+'\n    }'
        size = len(source.encode())
        if self.pending and self.pending_bytes+size > self.chunk_bytes:
            self._flush()
            filename = self.name+'.Initializers_'+str(len(self.chunks)).zfill(4)+'.cs'
        self.pending.append(source);self.pending_bytes += size
        self.parts.append(dict(method=name, file=filename, sourcePartIndex=index, sourceBytes=evidence,
                               sourceSha256=sha(self.raw[evidence['start']:evidence['end']]), returns=is_return,
                               placement='hoisted_declaration' if hoisted else 'source_order', blocked=bool(failure)))
        self.embedded.extend(dict(r, targetMethod=name, targetFile=filename) for r in embedded)

    def finish(self):
        if self.next_index != self.method['statementCount']:
            raise ValueError('Module statement coverage is incomplete')
        self._flush()
        rt, name = self.runtime, self.name
        fields = ['    internal dynamic '+r['field']+' = '+rt+'.Undefined;' for r in self.bindings.values()]
        fields += ['    internal dynamic Receiver;', '    internal '+rt+'Object Arguments;', '    internal '+rt+'Function FunctionSelf;']
        parent_param = ', '+self.parent.name+' parent' if self.parent else ''
        parent_arg = ', parent' if self.parent else ''
        if self.parent:fields.append('    internal '+self.parent.name+' Parent;')
        setup = ['        if (arguments == null) throw new System.ArgumentNullException("arguments");',
                 '        var context = new '+name+'();', '        context.Receiver = receiver;',
                 '        context.Arguments = '+rt+'.Arguments(arguments);', '        context.FunctionSelf = self;']
        if self.parent:setup.append('        context.Parent = parent ?? throw new System.ArgumentNullException("parent");')
        for index, parameter in enumerate(self.method.get('params', [])):
            setup.append('        context.'+self.bindings[parameter['bindingId']]['field']+' = arguments.Length > '+str(index)+' ? arguments['+str(index)+'] : '+rt+'.Undefined;')
        ordered = [p for p in self.parts if p['placement'] == 'hoisted_declaration']+[p for p in self.parts if p['placement'] != 'hoisted_declaration']
        for part in ordered:
            setup.append('        '+('return ' if part['returns'] else '')+part['method']+'(context);')
        if not any(p['returns'] for p in ordered):setup.append('        return '+rt+'.Undefined;')
        marker_kind = 'source-module' if self.method.get('isContainer') else 'source-function'
        source = 'public sealed partial class '+name+'\n{\n'+'\n'.join(fields)+'\n'
        source += '    public static dynamic Create('+parent_param.lstrip(', ')+') => new '+rt+'Function('+str(len(self.method.get('params', [])))+', (dynamic receiver, object[] arguments, '+rt+'Function self) => Invoke(receiver, arguments'+parent_arg+', self), true);\n'
        source += '    /* '+marker_kind+':'+self.method['id']+' */\n    public static dynamic Invoke(object receiver, object[] arguments'+parent_param+', '+rt+'Function self = null)\n    {\n'+'\n'.join(setup)+'\n    }\n}\n'
        units = [dict(name=name+'.cs', source=source), *self.chunks]
        return dict(units=units, usings=sorted(self.usings), sourceId=self.method['id'], sourceBytes=self.method['sourceBytes'], sourceSha256=self.method['sourceSha256'],
                    bindings=list(self.bindings.values()), parts=self.parts, excluded=self.excluded, blocked=self.blocked, diagnostics=self.diagnostics, embeddedFunctions=self.embedded,
                    sourceExecuted=False, boundary='Per-invocation environment and source-ordered parts; external APIs and native adoption require separate validation.')


def render_module(method, ast, raw, *, class_name, semantic_runtime, planner):
    """Compatibility wrapper for a single complete, statically pinned AST."""
    if ast.get('body', {}).get('type') != 'BlockStatement' or ast.get('start') != method['sourceBytes']['start'] or ast.get('end') != method['sourceBytes']['end']:
        raise ValueError('Module requires the complete pinned source function')
    bindings = {}
    def add(node, kind):
        if node.get('type') != 'Identifier' or not node.get('bindingId') or node.get('bindingAmbiguous'):
            raise ValueError('Module storage requires unambiguous identifier bindings')
        bid = node['bindingId']
        bindings.setdefault(bid, dict(id=bid,name=node['name'],kind=kind,sourceBytes=dict(start=node['start'],end=node['end'])))
    for p in ast.get('params', []):add(p,'parameter')
    for statement in ast['body']['body']:
        for node,kind in _own_declarations(statement):add(node,kind)
    meta = dict(method, astType=ast['type'], functionIdentifier=ast.get('id'), params=ast.get('params', []),
                async_=ast.get('async'), generator=ast.get('generator') or method.get('generator'),
                bindings=list(bindings.values()), statementCount=len(ast['body']['body']))
    meta['async'] = ast.get('async') or method.get('async')
    writer = ModuleEnvironment(meta, raw, class_name=class_name, semantic_runtime=semantic_runtime, planner=planner)
    for index, statement in enumerate(ast['body']['body']):
        a,b=statement['start'],statement['end']
        writer.accept(dict(moduleId=method['id'],index=index,sourceBytes=dict(start=a,end=b),sourceSha256=sha(raw[a:b]),ast=statement))
    result = writer.finish()
    result['source'] = '\n'.join(u['source'] for u in result['units'])
    return result


def prepare_modules(source, candidates, *, raw, namespace, draft_root, semantic_runtime, planner, scope, chunk_bytes=256*1024):
    """Build complete selected environments before the ordinary function writer.

    Original statements are processed one at a time. All output is returned
    together, so a rejected environment never publishes a half-built closure.
    """
    from grea.recovery.code.js.code_graph import draft_records
    wanted = {r['id']:r for r in candidates}
    writers, reports, files = {}, [], {}
    # The parser bounds one pass to 16 environments. Keep every lexical family
    # together, while independent top-level package definitions can span passes.
    batches, batch, family = [], [], []
    for item in sorted(candidates, key=lambda r: (r['sourceBytes']['start'], -r['sourceBytes']['end'])):
        if family and item['sourceBytes']['start'] >= family[0]['sourceBytes']['end']:
            if len(batch) + len(family) > 16:
                batches.append(batch)
                batch = []
            batch.extend(family)
            family = []
        family.append(item)
        if len(family) > 16:
            raise ValueError('A module closure exceeds 16 nested environments')
    if len(batch) + len(family) > 16:
        batches.append(batch)
        batch = []
    batches.append(batch + family)
    rows = (row for group in batches for row in draft_records(source, module_ids=[m['id'] for m in group]))
    for row in rows:
        if row['record'] == 'header':
            pending = list(row['moduleEnvironments'])
            while pending:
                rest = []
                for method in pending:
                    parent_id = method.get('parentModuleId')
                    if parent_id and parent_id not in writers:
                        rest.append(method);continue
                    if parent_id and method.get('lexicalParentFunctionId') != parent_id:
                        raise ValueError('Module closure crosses an unselected function environment')
                    pinned = wanted[method['id']]
                    if method['sourceSha256'] != pinned['sourceSha256'] or method['sourceBytes'] != pinned['sourceBytes']:
                        raise ValueError('Module selection source identity differs')
                    method = dict(method, isContainer=bool(pinned.get('isContainer')))
                    writers[method['id']] = ModuleEnvironment(method, raw,
                        class_name='SourceModule_'+sha(method['id'].encode())[:12], semantic_runtime=semantic_runtime,
                        planner=planner, scope=scope, parent=writers.get(parent_id), modules=writers, chunk_bytes=chunk_bytes)
                if len(rest) == len(pending):raise ValueError('Module parent graph is incomplete or cyclic')
                pending = rest
        elif row['record'] == 'module-part':
            writers[row['moduleId']].accept(row)
    for writer in writers.values():
        report = writer.finish()
        # Attribute each renderer diagnostic to its narrowest physical source
        # function. Initializer-only diagnostics stay on the module report.
        from bisect import bisect_right
        functions = sorted(report['embeddedFunctions'], key=lambda r:(r['sourceBytes']['start'],-r['sourceBytes']['end']))
        starts, stack, parents = [], [], {}
        for index, function in enumerate(functions):
            span = function['sourceBytes'];starts.append(span['start']);function['diagnostics'] = []
            while stack and span['start'] >= functions[stack[-1]]['sourceBytes']['end']:stack.pop()
            parents[index] = stack[-1] if stack else None
            stack.append(index)
        for diagnostic in report['diagnostics']:
            span = diagnostic.get('sourceBytes') or {}
            if type(span.get('start')) is not int or type(span.get('end')) is not int:continue
            index = bisect_right(starts,span['start'])-1
            while index is not None and index >= 0:
                if functions[index]['sourceBytes']['end'] >= span['end']:
                    functions[index]['diagnostics'].append(diagnostic);break
                index = parents[index]
        paths = {}
        for unit in report.pop('units'):
            path = draft_root+'/Modules/'+unit['name'];paths[unit['name']] = path
            files[path] = ('\n'.join('using '+u+';' for u in report['usings'])+'\nnamespace '+namespace+' {\n'+unit['source']+'\n}\n').encode()
        report.update(targetClass=writer.name,targetPath=paths[writer.name+'.cs'],targetPaths=list(paths.values()),
                      parentModuleId=writer.method.get('parentModuleId'), isContainer=writer.method.get('isContainer',False))
        if 'packageId' in wanted[writer.method['id']]:
            report['packageId'] = wanted[writer.method['id']]['packageId']
        for part in report['parts']:part['targetPath'] = paths[part.pop('file')]
        for embedded in report['embeddedFunctions']:embedded['targetPath'] = paths[embedded.pop('targetFile')]
        reports.append(report)
    return files, reports
