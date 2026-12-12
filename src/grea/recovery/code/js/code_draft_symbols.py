"""Source-binding names for full drafts; no textual search/replace or runtime inference."""
from __future__ import annotations
import hashlib
import re
from collections import Counter, defaultdict


def _hash(value):return hashlib.sha256(str(value).encode()).hexdigest()[:8]


class DraftSymbols:
    def __init__(self, header, class_names, identifier_normalizer):
        self.normalize=identifier_normalizer
        self.classes={r['id']:r for r in header.get('classes',[]) if isinstance(r,dict) and isinstance(r.get('id'),str)}
        self.class_names=dict(class_names);self.by_binding={}
        for cid,row in self.classes.items():
            for key in ('bindingId','constructorBindingId'):
                if isinstance(row.get(key),str):self.by_binding[row[key]]=cid
        self.mutated=set(header.get('draftMutatedBindings',[]))
        self.value_owners=set(header.get('draftValueOwners',[]))
        self.class_aliases={}
        pending=list(header.get('draftBindingAliases', []))
        while pending:
            next_pending=[]
            for row in pending:
                bid,target=row['bindingId'],row['targetBindingId']
                cid=self.by_binding.get(target)
                if bid in self.mutated or target in self.mutated:continue
                if cid is None:
                    next_pending.append(row);continue
                if self.classes[cid].get('bindingMutations'):continue
                self.by_binding[bid]=cid
                self.class_aliases[bid]=dict(row,classId=cid)
            if len(next_pending)==len(pending):break
            pending=next_pending
        self.targets={};self.symbols=defaultdict(list);self.stats=Counter();self.declarations=[]
        rows=[('method',r)for r in header.get('draftDeclarations',[])]+[('field',r)for r in header.get('draftFields',[])]+[('property',r)for r in header.get('draftProperties',[])]
        owners={r.get('ownerBindingId') for _,r in rows if r.get('ownerBindingId')}
        self.owner_classes={bid:self.class_name(self.by_binding.get(bid,bid))for bid in (owners|set(self.by_binding))-self.value_owners}
        used=defaultdict(set);field_targets={}
        for kind,row in sorted(rows,key=lambda pair:((pair[1].get('sourceBytes')or{}).get('start',0),pair[0],pair[1].get('id',''))):
            sid=row.get('id');name=row.get('name');bucket=self.bucket(row)
            if not isinstance(sid,str) or not isinstance(name,str):continue
            key=(bucket,name,bool(row.get('static',True)))
            if kind=='field' and key in field_targets:
                target=field_targets[key]
            else:
                target=self.normalize(name,'DraftMethod'if kind=='method'else'DraftField')
                if target.casefold()==self.class_name(bucket).casefold():target+='_DraftMethod'if kind=='method'else'_DraftField'
                if target.casefold() in used[bucket]:
                    target+='_'+_hash(sid if kind=='method'else name)
                    suffix=2;base=target
                    while target.casefold()in used[bucket]:target=base+'_'+str(suffix);suffix+=1
                used[bucket].add(target.casefold())
                if kind=='field':field_targets[key]=target
            self.targets[(kind,sid)]=target
            record=dict(kind=kind,id=sid,sourceName=name,bucket=bucket,targetClass=self.class_name(bucket),targetName=target,static=bool(row.get('static',True)))
            self.declarations.append(record)
            if kind in ('field','property') or row.get('kind')=='indexed_method':
                # Static aliases of a constructor share one semantic source owner.
                symbol=(bucket,name,bool(row.get('static',True)))
                candidate=dict(record)
                if kind=='field':candidate['id']='field:'+name
                if not any(x['kind']==candidate['kind'] and x['id']==candidate['id']for x in self.symbols[symbol]):self.symbols[symbol].append(candidate)
        self.stats['plannedDeclarations']=len(self.declarations)
        self.stats['uniqueFields']=len(field_targets)
        self.stats['ambiguousMemberKeys']=sum(len(v)>1 for v in self.symbols.values())
        self.callables={}
        self.function_declarations={r['id']:r for r in header.get('draftDeclarations', [])}
        self.argument_frames={r['id'] for r in header.get('draftDeclarations',[]) if 'parameters' in r and r.get('functionType') != 'ArrowFunctionExpression'
                              and all(p.get('binding')=='Identifier' for p in r['parameters'])}
        for row in header.get('draftDeclarations',[]):
            bid=row.get('directCallableBindingId')
            if bid and bid not in self.mutated:
                self.callables[bid]=dict(ownerClass=self.class_name(self.bucket(row)),name=self.target_name(row),sourceDeclarationId=row['id'],argumentArray=row['id'] in self.argument_frames)

    def bucket(self,row):
        cid=row.get('classId')
        if cid in self.classes:return cid
        owner=row.get('ownerBindingId')
        return self.by_binding.get(owner,owner) if isinstance(owner,str) else 'function:'+str(row.get('id','unknown'))

    def class_name(self,bucket):
        if bucket in self.class_names:return self.class_names[bucket]
        prefix='Function_'if str(bucket).startswith('function:')else'Unresolved_'
        return prefix+hashlib.sha256(str(bucket).encode()).hexdigest()[:10]

    def target_name(self,row,kind='method'):
        return self.targets.get((kind,row.get('id')),self.normalize(row.get('name'),'DraftMethod'if kind=='method'else'DraftField'))

    def capture_parameters(self,method):
        result=[];seen=set()
        for row in method.get('captures',[]):
            bid=row.get('bindingId')
            if not isinstance(bid,str) or bid in seen:continue
            if bid in self.owner_classes and bid not in self.mutated:continue
            seen.add(bid)
            name=re.sub(r'[^A-Za-z0-9_]','_',str(row.get('name')or'captured'))
            result.append(dict(bindingId=bid,sourceName=row.get('name'),targetName='__capture_'+name+'_'+_hash(bid)))
        return result

    def annotate(self,ast,method,captures=None):
        """Annotate source AST using exact binding/owner identities only.

        Ordinary function ``this`` remains dynamic. Worker marks lexical arrow
        ``this`` and known method owners; unknown or mutated bindings stay visible.
        """
        if not isinstance(ast,dict):return ast
        if captures is None:captures=method.get('captureParameters',[])
        capture_names={r['bindingId']:r['targetName']for r in captures or [] if isinstance(r,dict)and isinstance(r.get('bindingId'),str)and isinstance(r.get('targetName'),str)}
        from grea.recovery.code.js.code_draft_lexical import plan
        lexical_owners, lexical_members = plan(ast, self.function_declarations, self.classes, self.class_aliases)
        lexical_owners.update(method.get('environmentBindings', {}))
        value_constructors = set(lexical_owners) | set(capture_names)
        source_value_environment = method.get('sourceValueEnvironment', False)
        self.stats['lexicalValueOwners'] += len(lexical_owners)
        self.stats['lexicalValueMembers'] += len(lexical_members)
        todo=[ast]
        while todo:
            node=todo.pop()
            if not isinstance(node,dict):continue
            if node.get('type')=='CallExpression' and node.get('callee',{}).get('type')=='Identifier':
                target=self.callables.get(node['callee'].get('bindingId'))
                if target and node['callee'].get('bindingId') not in lexical_owners:
                    node['_draftCallTarget']=target
                    self.stats['mappedFunctionCalls']+=1
            if node.get('type')=='Identifier':
                bid=node.get('bindingId')
                if bid in capture_names:node['_draftIdentifierTarget']=capture_names[bid]
                elif bid in self.owner_classes and bid not in self.mutated and bid not in lexical_owners and bid not in self.class_aliases:node['_draftIdentifierTarget']=self.owner_classes[bid]
            elif node.get('type')=='NewExpression' and node.get('callee',{}).get('bindingId') in value_constructors:
                node['_draftValueConstruction']=True
            elif node.get('type')=='NewExpression' and node.get('callee',{}).get('bindingId') in self.class_aliases:
                node['callee']['_draftIdentifierTarget']=self.owner_classes[node['callee']['bindingId']]
            elif (node.get('type')=='BinaryExpression' and node.get('operator')=='instanceof'
                  and node.get('right',{}).get('bindingId') in lexical_owners):
                node['_draftValueInstanceOf']=True
            elif node.get('type')=='MemberExpression':
                obj=node.get('object')or{};prop=node.get('property')or{}
                name=prop.get('value')if node.get('computed')and prop.get('type')=='Literal'else prop.get('name')if not node.get('computed')else None
                this=obj.get('type')=='ThisExpression'
                alias=obj.get('instanceOwnerBindingId') or (obj.get('thisAliasOwnerBindingId') if obj.get('type')=='Identifier' else None)
                bid=obj.get('thisOwnerBindingId')if this else alias or (obj.get('bindingId')if obj.get('type')=='Identifier'else None)
                static=bool(obj.get('thisStatic'))if this else bool(obj.get('thisAliasStatic')) if alias else True
                bucket=self.by_binding.get(bid,bid)
                values=self.symbols.get((bucket,name,static),[])if isinstance(name,str)else []
                # The local instance receiver is not the mutable constructor
                # variable. Its declared member spelling remains the same when
                # a decorator/reassignment changes that external variable.
                instance_receiver = not static and bool(this or alias)
                # Factory instances carry JavaScript prototypes, including when
                # the inferred owner also has a standalone C# draft declaration.
                if isinstance(name, str) and (bid in self.value_owners | lexical_owners
                                              or source_value_environment and instance_receiver):
                    node['_draftMember']=dict(name=name,receiver='source_record',sourceDeclarationId=values[0]['id'] if len(values)==1 else None)
                    self.stats['mappedSourceRecordMembers']+=1
                elif bid in self.owner_classes and (bid not in self.mutated or instance_receiver) and len(values)==1:
                    item=values[0];node['_draftMember']=dict(name=item['targetName'],ownerClass=self.owner_classes[bid],receiver='static_owner'if static else'source',sourceDeclarationId=item['id'],argumentArray=item['kind']=='method' and item['id'] in self.argument_frames)
                    self.stats['mappedMemberReferences']+=1
                    if bid in self.mutated:self.stats['mappedInstanceMembersOfMutatedOwner']+=1
                elif (obj.get('type') == 'Identifier' and obj.get('name') in ('Math', 'Object', 'cc', 'console')
                      and obj.get('bindingId') is None and not obj.get('bindingAmbiguous')):
                    # Known renderer adapters retain their own conservative API diagnostics.
                    pass
                else:
                    if obj.get('type') == 'Identifier' and not alias and static and bid in self.owner_classes and bid not in self.mutated:
                        # A type-qualified member is not a parenthesized value.
                        # This does not turn constructor-as-value uses into types.
                        node['_draftTypeReceiver'] = self.owner_classes[bid]
                    if this and static and bid in self.owner_classes and bid not in self.mutated:
                        # Receiver identity is proven even when a getter/member is not indexed.
                        obj['_draftStaticThisOwner'] = self.owner_classes[bid]
                    reason=('mutated_owner_binding'if bid in self.mutated else'ambiguous_source_member'if len(values)>1 else'unknown_owner_member'if bid in self.owner_classes else'unknown_receiver_type')
                    node['_draftUnresolvedMember']=dict(reason=reason,sourceName=name,bindingId=bid)
                    self.stats['unresolvedMemberReferences']+=1
            for key,value in tuple(node.items()):
                if key.startswith('_draft'):continue
                if isinstance(value,dict):todo.append(value)
                elif isinstance(value,list):todo.extend(x for x in value if isinstance(x,dict))
        return ast

    def summary(self):
        return dict(schemaVersion=1,strategy='source-binding-owner-and-exact-member-identity',counts=dict(self.stats),classAliases=list(self.class_aliases.values()),mutatedOwnerBindings=sorted(self.mutated&set(self.owner_classes)),ambiguousMembers=[dict(owner=key[0],sourceName=key[1],static=key[2],declarations=[v['id']for v in values])for key,values in self.symbols.items()if len(values)>1])
