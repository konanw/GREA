"""Infer complete, source-pinned hosts for the existing typed module emitter.

Inference narrows an explicit call domain; it does not prove arbitrary JS types.
Unknown/contradictory constraints block the host instead of emitting stubs.
"""
from grea.recovery.code.js.code_graph import facts
from grea.recovery.code.js.code_semantics import walk, property_name, parse_type
from grea.recovery.io import read, safe, sha, load, write_json, new_output


def infer(source, request):
    raw = read(safe(source))
    if request.get('schemaVersion') != 1 or sha(raw) != request.get('sourceSha256'):
        raise ValueError('Exact source identity required')
    hosts = request.get('hosts', [])
    if not 1 <= len(hosts) <= 64 or len({h['classId'] for h in hosts}) != len(hosts):
        raise ValueError('Select 1..64 distinct hosts')
    index = facts(source, sha(raw))
    classes = {c['id']: c for c in index['classes']}
    ids = []
    for h in hosts:
        c = classes.get(h['classId'])
        if not c or c['sourceSha256'] != h['classSha256'] or c['bindingMutations']:
            raise ValueError('Stable source class identity required')
        ids.extend(c['methods'])
    if not 1 <= len(ids) <= 256:
        raise ValueError('Complete hosts must fit the existing 256 method budget')
    graph = facts(source, sha(raw), ids)
    asts = {r['method']['id']: r['ast'] for r in graph['selected']}
    constructors = {r['classId']: r for r in graph['constructors']}
    names = [h['targetClass'] for h in hosts]
    modules, diagnostics = [], []
    for host in hosts:
        cls = classes[host['classId']]
        if not cls.get('simpleFactory'):
            diagnostics.append({'host':host['targetClass'],'reason':'Factory has inheritance, accessors or unsupported initialization effects'})
            continue
        ctor = constructors[cls['id']]
        original = [r for r in graph['methods'] if r['classId'] == cls['id']]
        if any(r['static'] for r in original):
            diagnostics.append({'host':host['targetClass'],'reason':'Mixed/static hosts require a separate initialization contract'})
            continue
        rows = [{'id':'constructor','name':'__SourceConstructor','ast':ctor['ast'],'returns':'Void',
                 'parameters':host['constructorParameters']}] + [
            {'id':r['id'],'name':r['name'],'ast':asts[r['id']],
             **host.get('methodHints',{}).get(r['name'],{})} for r in original]
        try:
            solver = Solver(host['targetClass'], rows, names)
            solver.solve()
            methods = []
            for r, origin in zip(rows[1:], original):
                methods.append(dict(id=origin['id'],name=origin['name'],sha256=origin['sourceSha256'],
                                    parameters=solver.parameters(r),returns=solver.returns[r['name']],
                                    locals=solver.locals(r)))
            modules.append(dict(id=host['targetClass'],targetClass=host['targetClass'],
                classId=cls['id'],classSha256=cls['sourceSha256'],fields=solver.fields,
                completeHost=True,constructor=dict(sha256=ctor['sourceSha256'],
                parameters=solver.parameters(rows[0]),locals=solver.locals(rows[0])),methods=methods))
        except ValueError as error:
            diagnostics.append({'host':host['targetClass'],'reason':str(error)})
    contract = dict(schemaVersion=1,sourceSha256=sha(raw),namespace=request['namespace'],
                    callDomain=request['callDomain'],records=[],modules=modules)
    return dict(schemaVersion=1,status='inferred' if not diagnostics else 'blocked',contract=contract,
                diagnostics=diagnostics,sourceExecuted=False,
                boundary='Complete prototype methods and source constructor only. No source inheritance/accessors/dynamic member replacement claim.')


class Solver:
    def __init__(self, target, rows, names):
        self.target,self.rows,self.names=target,rows,names
        self.bindings={};self.fields={};self.returns={};self.methods={r['name']:r for r in rows};self.changed=False
        if len(self.methods)!=len(rows):raise ValueError('Duplicate method names')
        for r in rows:
            hints=r.get('parameters',[None]*len(r['ast']['params']))
            if len(hints)!=len(r['ast']['params']):raise ValueError('Parameter count differs')
            for n,t in zip(r['ast']['params'],hints):
                if t:self.put(self.bindings,n.get('bindingId'),t)
            if r.get('returns'):self.put(self.returns,r['name'],r['returns'])
        # Counted loop induction variables are bounded Index under this contract.
        for r in rows:
            for n in walk(r['ast']):
                if n.get('type')=='ForStatement' and n.get('init',{}).get('type')=='VariableDeclaration':
                    test=n.get('test') or {};up=n.get('update') or {};ds=[d for d in n['init']['declarations'] if d['id'].get('bindingId')==up.get('argument',{}).get('bindingId')]
                    if len(ds)==1 and ds[0].get('init',{}).get('type')=='Literal' and type(ds[0]['init'].get('value')) is int and property_name(test.get('right',{}))=='length' and test.get('operator')=='<' and up.get('operator')=='++' and ds[0]['id'].get('bindingId')==test.get('left',{}).get('bindingId')==up.get('argument',{}).get('bindingId'):
                        self.put(self.bindings,ds[0]['id']['bindingId'],'Index')

    def put(self, table, key, typ):
        if typ is None:return None
        parse_type(typ,self.names)
        if not key:raise ValueError('Ambiguous lexical binding')
        old=table.get(key)
        if old and old!=typ:raise ValueError('Conflicting types for '+str(key)+': '+old+' / '+typ)
        if old is None:table[key]=typ;self.changed=True
        return typ

    def typ(self,n,expected=None):
        if not n:return None
        k=n.get('type');p=property_name(n)
        if k=='Literal':
            v=n.get('value')
            return 'Boolean' if type(v) is bool else ('Index' if expected=='Index' else 'Number') if type(v) in (int,float) else 'String' if isinstance(v,str) else None
        if k=='Identifier':return self.bindings.get(n.get('bindingId')) or self.put(self.bindings,n.get('bindingId'),expected)
        if k=='ThisExpression':return self.target
        if k=='MemberExpression':
            if n['object']['type']=='ThisExpression':return self.fields.get(p) or self.put(self.fields,p,expected)
            base=self.typ(n['object'])
            if base and n.get('computed'):
                self.typ(n['property'],'Index')
                return base[5:-1] if base.startswith('List<') else None
            if base and base.startswith('List<') and p=='length':return 'Index'
            if base==self.target:return self.fields.get(p)
            return None
        if k=='ArrayExpression':return expected
        if k=='AssignmentExpression':
            left=self.typ(n['left']);right=self.typ(n['right'],left)
            if left is None and right:self.typ(n['left'],right)
            elif left and right and left!=right:raise ValueError('Conflicting assignment types')
            return left or right
        if k=='UnaryExpression':
            t=self.typ(n['argument'])
            return 'Boolean' if n['operator']=='!' else t if n['operator'] in ('-','+') else None
        if k=='BinaryExpression':
            op=n['operator'];a=self.typ(n['left']);b=self.typ(n['right'])
            if a is None and b:self.typ(n['left'],b)
            if b is None and a:self.typ(n['right'],a)
            return 'Boolean' if op in ('==','===','!=','!==','<','>','<=','>=') else 'Index' if expected=='Index' and op in ('+','-','*') else 'Number' if a in ('Index','Number') and b in ('Index','Number') else 'String' if a==b=='String' and op=='+' else None
        if k=='LogicalExpression':
            a=self.typ(n['left']);b=self.typ(n['right'],expected);return a if a==b else None
        if k=='ConditionalExpression':
            self.typ(n['test']);a=self.typ(n['consequent'],expected);b=self.typ(n['alternate'],expected or a);return a if a==b else None
        if k=='SequenceExpression':
            for x in n['expressions'][:-1]:self.typ(x)
            return self.typ(n['expressions'][-1],expected)
        if k!='CallExpression':return None
        callee=n['callee'];args=n['arguments'];prop=property_name(callee)
        if not prop:return None
        receiver=callee['object']
        if receiver['type']=='ThisExpression' and prop in self.methods:
            target=self.methods[prop]
            if len(args)!=len(target['ast']['params']):raise ValueError('Call arity differs: '+prop)
            for arg,param in zip(args,target['ast']['params']):
                t=self.bindings.get(param.get('bindingId'));actual=self.typ(arg,t)
                if actual and not t:self.put(self.bindings,param.get('bindingId'),actual)
            return self.returns.get(prop)
        if receiver.get('name')=='Math' and not receiver.get('bindingId'):
            for a in args:self.typ(a,'Number')
            return 'Number'
        if receiver.get('name')=='Array' and not receiver.get('bindingId') and prop=='from' and len(args)==1:return self.typ(args[0])
        base=self.typ(receiver)
        if prop=='push' and len(args)==1:
            elem=self.typ(args[0],base[5:-1] if base and base.startswith('List<') else None)
            if not base and elem:self.typ(receiver,'List<'+elem+'>')
            return 'Index'
        if base and base.startswith('Map<'):
            t=parse_type(base,self.names)
            if prop=='keys':return 'List<'+t.args[0].kind+'>'
            if prop=='get':
                from grea.recovery.code.js.code_source_proofs import map_lookup_present
                return t.args[1].kind if map_lookup_present(self.current['ast'],n) else None
        if base and base.startswith('List<'):
            elem=base[5:-1]
            if prop in ('forEach','sort') and len(args)==1 and args[0]['type'] in ('FunctionExpression','ArrowFunctionExpression'):
                cb=args[0]
                for param in cb['params']:self.put(self.bindings,param.get('bindingId'),elem)
                self.scan(cb['body'],None)
                return base if prop=='sort' else 'Void'
        return None

    def scan(self,n,method):
        if not isinstance(n,dict):return
        k=n.get('type')
        if k in ('FunctionExpression','FunctionDeclaration','ArrowFunctionExpression'):return
        if k=='VariableDeclarator':
            current=self.bindings.get(n['id'].get('bindingId'));typ=self.typ(n.get('init'),current)
            if typ:self.put(self.bindings,n['id'].get('bindingId'),typ)
        elif k=='ReturnStatement':
            expected=self.returns.get(method);t=self.typ(n.get('argument'),expected) if n.get('argument') else 'Void'
            if method and t:self.put(self.returns,method,t)
        elif k in ('AssignmentExpression','CallExpression','BinaryExpression'):self.typ(n)
        for value in n.values():
            if isinstance(value,dict):self.scan(value,method)
            elif isinstance(value,list):
                for v in value:self.scan(v,method)

    def solve(self):
        for _ in range(64):
            self.changed=False
            for row in self.rows:
                self.current=row;self.scan(row['ast']['body'],row['name'])
            if not self.changed:break
        else:raise ValueError('Type constraints exceeded iteration budget')
        for row in self.rows:
            if row['name'] not in self.returns:raise ValueError('Unknown return type: '+row['name'])
            self.parameters(row);self.locals(row)

    def parameters(self,row):
        out=[self.bindings.get(p.get('bindingId')) for p in row['ast']['params']]
        if None in out:raise ValueError('Unknown parameter type: '+row['name'])
        return out

    def locals(self,row):
        out={}
        for n in walk(row['ast']):
            if n.get('type')=='VariableDeclarator':
                key=n['id'].get('bindingId');typ=self.bindings.get(key)
                if not typ:raise ValueError('Unknown local: '+str(n['id'].get('name')))
                out[key]=typ
        return out


def run(source, manifest, output):
    spec=load(read(safe(manifest)));result=infer(source,spec)
    out=new_output(output,[safe(source),safe(manifest)])
    write_json(out/'host-inference.json',result)
    if result['status']=='inferred':write_json(out/'module-contract.json',result['contract'])
    return dict(status=result['status'],hosts=len(result['contract']['modules']),
                report=str(out/'host-inference.json'),contract=str(out/'module-contract.json') if result['status']=='inferred' else None)
