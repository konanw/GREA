'use strict';
// Static lexical identity only. Never invoke a factory, import, getter or source program.
const fs=require('node:fs'),crypto=require('node:crypto'),acorn=require('./sources/acorn.cjs');
const raw=fs.readFileSync(0);
if(raw.length>32*1024*1024)throw Error('CODE_SOURCE_BYTE_BUDGET');
const source=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(raw);
const ast=acorn.parse(source,{ecmaVersion:2020,sourceType:'script',allowReturnOutsideFunction:true});
const offsets=require('./sources/source-offsets.cjs')(source),hash=b=>crypto.createHash('sha256').update(b).digest('hex');
const range=n=>({start:offsets[n.start],end:offsets[n.end]}),digest=n=>hash(raw.subarray(offsets[n.start],offsets[n.end]));
const property=n=>n?.type==='MemberExpression'?(!n.computed&&n.property.type==='Identifier'?n.property.name:n.property.type==='Literal'&&typeof n.property.value==='string'?n.property.value:null):null;
const key=n=>n?.type==='Identifier'?n.name:n?.type==='Literal'&&typeof n.value==='string'?n.value:null;
const isFunction=n=>['FunctionExpression','FunctionDeclaration','ArrowFunctionExpression'].includes(n?.type);
const parent=new WeakMap(),ownerScope=new WeakMap(),declarationBindings=new WeakMap(),bindingNodes=new Map(),scopes=[],bindings=[],functions=[],methods=[],classes=[],mutations=[],registrations=[];
const newScope=(node,outer,kind)=>{const s={id:scopes.length,parent:outer?.id??null,kind,sourceBytes:range(node),names:new Map()};scopes.push(s);return s;};
function hasUseStrict(statements) {
 if (!Array.isArray(statements)) return false;
 for (const statement of statements) {
  if (typeof statement.directive !== 'string') break;
  if (statement.directive === 'use strict') return true;
 }
 return false;
}
const strictWrites=new WeakSet();
const root=newScope(ast,null,'program'),stack=[[ast,null,root,0,hasUseStrict(ast.body)]];let nodes=0;
const declare=(scope,id,node,kind)=>{
 if(!id)return null;
 if(id.type!=='Identifier')return null;
 let s=scope;if(kind==='var')while(s.kind!=='function'&&s.parent!==null)s=scopes[s.parent];
 // Repeated var declarations (including a var of a parameter) share storage.
 // Keep their initializer writes visible below; never treat reassignment as an alias.
 const previous=s.names.get(id.name)||[];
 if(kind==='var'&&previous.length===1&&['var','parameter'].includes(previous[0].kind)){declarationBindings.set(id,previous[0]);return previous[0];}
 const b={id:'binding@'+offsets[id.start],name:id.name,scope:s.id,kind,sourceBytes:range(node),identifierBytes:range(id),declarationSha256:digest(node)};
 bindings.push(b);bindingNodes.set(b.id,node);declarationBindings.set(id,b);const values=s.names.get(id.name)||[];values.push(b);s.names.set(id.name,values);return b;
};
while(stack.length){
 const[n,p,s,depth,inheritedStrict]=stack.pop();if(++nodes>4000000||depth>512)throw Error('CODE_AST_BUDGET');
 let strict=inheritedStrict || n.type==='ClassDeclaration' || n.type==='ClassExpression';
 if(p)parent.set(n,p);let local=s;
 if(n.type==='FunctionDeclaration')declare(s,n.id,n,'function');
 if(isFunction(n)){
  strict=strict || hasUseStrict(n.body.body);
  local=newScope(n,s,'function');functions.push(n);
  if(n.type==='FunctionExpression'&&n.id)declare(local,n.id,n,'function-self');
  for(const arg of n.params)declare(local,arg,arg,'parameter');
 }else if(n.type==='BlockStatement')local=newScope(n,s,'block');
 else if(n.type==='CatchClause'){local=newScope(n,s,'catch');declare(local,n.param,n.param,'catch');}
 ownerScope.set(n,local);
 if(strict && n.type==='Identifier' && p){
  const assigned=p.left===n && (p.type==='AssignmentExpression' || p.type==='ForInStatement' || p.type==='ForOfStatement');
  if(assigned || (p.type==='UpdateExpression' && p.argument===n))strictWrites.add(n);
 }
 if(n.type==='VariableDeclarator')declare(local,n.id,n,parent.get(p)?.kind||p?.kind||'var');
 if(n.type==='ClassDeclaration'&&n.id)declare(local,n.id,n,'class');
 for(const[k,v]of Object.entries(n)){
  if(k==='start'||k==='end')continue;
  if(Array.isArray(v)){for(let i=v.length-1;i>=0;i--)if(v[i]&&typeof v[i].type==='string')stack.push([v[i],n,local,depth+1,strict]);}
  else if(v&&typeof v.type==='string')stack.push([v,n,local,depth+1,strict]);
 }
}
const resolve=(name,scope)=>{
 let s=scope;
 while(s){const values=s.names.get(name);if(values){const ids=[...new Set(values.map(b=>b.id))];return ids.length===1?values[0]:{ambiguous:true,name,bindingIds:ids};}s=s.parent===null?null:scopes[s.parent];}
 return null;
};
const literalString=n=>n?.type==='Literal'&&typeof n.value==='string'?n.value:null;
const dataStack=[ast];
while(dataStack.length){
 const n=dataStack.pop();
 if(n.type==='VariableDeclarator'&&n.id.type==='Identifier'&&n.init){
  const b=resolve(n.id.name,ownerScope.get(n));
  if(b&&!b.ambiguous&&bindingNodes.get(b.id)!==n)mutations.push({name:n.id.name,bindingId:b.id,sourceBytes:range(n),operator:'var_initializer'});
 }
 if((n.type==='AssignmentExpression'||n.type==='UpdateExpression')&&(n.left||n.argument)?.type==='Identifier'){
  const id=n.left||n.argument,b=resolve(id.name,ownerScope.get(n));mutations.push({name:id.name,bindingId:b?.id??null,sourceBytes:range(n),operator:n.operator});
 }
 if(n.type==='CallExpression'&&property(n.callee)==='push'&&property(n.callee.object)==='_RF'&&n.callee.object.object?.name==='cc'&&n.arguments.length===3){
  const identity=literalString(n.arguments[1]),name=literalString(n.arguments[2]);
  if(identity&&name)registrations.push({identity,name,scope:ownerScope.get(n).id,sourceBytes:range(n)});
 }
 for(const[k,v]of Object.entries(n)){if(k==='start'||k==='end')continue;if(Array.isArray(v)){for(const x of v)if(x&&typeof x.type==='string')dataStack.push(x);}else if(v&&typeof v.type==='string')dataStack.push(v);}
}
const identifierBinding=n=>{const p=parent.get(n);if((p?.type==='MemberExpression'&&p.property===n&&!p.computed)||(p?.type==='Property'&&p.key===n&&!p.computed&&!p.shorthand))return null;return declarationBindings.get(n)||resolve(n.name,ownerScope.get(n));};
const factoryClass=new WeakMap();
for(const fn of functions){
 const call=parent.get(fn),declaration=call&&parent.get(call);
 if(fn.type!=='FunctionExpression'||call?.type!=='CallExpression'||call.callee!==fn||declaration?.type!=='VariableDeclarator'||declaration.id.type!=='Identifier')continue;
 const returns=fn.body.body.filter(n=>n.type==='ReturnStatement');if(returns.length!==1)continue;
 let last=returns[0].argument;if(last?.type==='SequenceExpression')last=last.expressions.at(-1);
 if(last?.type!=='Identifier')continue;
 const constructor=resolve(last.name,ownerScope.get(last));
 if(!constructor||constructor.ambiguous||constructor.kind!=='function')continue;
 const b=resolve(declaration.id.name,ownerScope.get(declaration));
 if(!b||b.ambiguous)continue;
 const c={id:'class@'+b.id,name:declaration.id.name,bindingId:b.id,constructorBindingId:constructor.id,constructorAlias:last.name,
   sourceBytes:range(fn),sourceSha256:digest(fn),enclosingScope:ownerScope.get(declaration).id,methods:[],methodBindings:[],inheritance:'unresolved-unless-explicitly-proven',
   constructorDeclarationBytes:constructor.sourceBytes,constructorDeclarationSha256:constructor.declarationSha256,
   bindingMutations:mutations.filter(m=>m.bindingId===b.id||m.bindingId===constructor.id)};
 const sequence=returns[0].argument?.type==='SequenceExpression'?returns[0].argument.expressions:[returns[0].argument];
 const ctorNode=fn.body.body.find(n=>n.type==='FunctionDeclaration'&&range(n).start===constructor.sourceBytes.start);
 c.simpleFactory=fn.params.length===0&&call.arguments.length===0&&!!ctorNode&&fn.body.body.length===2&&fn.body.body[1]===returns[0]&&sequence.slice(0,-1).every(n=>n?.type==='AssignmentExpression'&&n.operator==='='&&n.right.type==='FunctionExpression'&&n.left.type==='MemberExpression'&&!n.left.computed&&property(n.left.object)==='prototype'&&n.left.object.object.type==='Identifier'&&resolve(n.left.object.object.name,ownerScope.get(n))?.id===constructor.id);
 classes.push(c);factoryClass.set(fn,c);
}
for(const c of classes){
 const names=registrations.filter(r=>r.scope===c.enclosingScope&&r.sourceBytes.end<=c.sourceBytes.start).sort((a,b)=>b.sourceBytes.end-a.sourceBytes.end);
 c.precedingRegistration=names[0]||null;
 // Merely a preceding syntax observation, never proof that a runtime class registered.
}
const enclosingClass=n=>{for(let p=n;p;p=parent.get(p)){const c=factoryClass.get(p);if(c)return c;}return null;};
const methodByFunction=new WeakMap();
for(const fn of functions){
 const assignment=parent.get(fn);if(assignment?.type!=='AssignmentExpression'||assignment.operator!=='='||assignment.right!==fn)continue;
 const left=assignment.left,name=property(left);if(!name)continue;
 const base=left.object;let receiver=null,stat=true;
 if(property(base)==='prototype'&&base.object.type==='Identifier'){receiver=base.object;stat=false;}
 else if(base.type==='Identifier')receiver=base;
 if(!receiver)continue;
 const binding=resolve(receiver.name,ownerScope.get(assignment)),c=enclosingClass(assignment);
 const belongs=c&&binding&&!binding.ambiguous&&binding.id===c.constructorBindingId;
 const row={id:'method@'+offsets[assignment.start],name,ownerAlias:receiver.name,ownerBindingId:binding?.id??null,
   classId:belongs?c.id:null,static:stat,sourceBytes:range(assignment),sourceSha256:digest(assignment),
   functionBytes:range(fn),bodySha256:digest(fn.body),parameters:fn.params.map(n=>({name:n.type==='Identifier'?n.name:null,binding:n.type})),
   async:!!fn.async,generator:!!fn.generator,calls:[],captures:[],writes:[],sourceExecuted:false};
 methods.push(row);methodByFunction.set(fn,row);if(belongs){c.methods.push(row.id);c.methodBindings.push({id:row.id,name,static:stat,sourceSha256:row.sourceSha256});}
}
const bodyFacts=(fn,row)=>{
 const todo=[fn.body],captures=new Map();let visited=0;
 while(todo.length){
  const n=todo.pop();if(++visited>300000){row.calls=[];row.captures=[];row.writes=[];row.factsCoverage='deferred-method-node-budget';return;}
  if(n.type==='CallExpression'){
   let text=null,b=null,member=null;
   if(n.callee.type==='Identifier'){text=n.callee.name;b=resolve(text,ownerScope.get(n));}
   else if(n.callee.type==='MemberExpression'){
    member=property(n.callee);const receiver=n.callee.object;
    text=receiver.type==='Identifier'?receiver.name:receiver.type==='ThisExpression'?'this':null;
    if(receiver.type==='Identifier')b=resolve(receiver.name,ownerScope.get(n));
   }
   row.calls.push({receiver:text,member,bindingId:b&&!b.ambiguous?b.id:null,ambiguous:!!b?.ambiguous,
     argumentCount:n.arguments.length,sourceBytes:range(n),computed:n.callee.type==='MemberExpression'&&!member});
  }
  if(n.type==='AssignmentExpression'&&n.left.type==='Identifier')row.writes.push({name:n.left.name,binding:resolve(n.left.name,ownerScope.get(n)),sourceBytes:range(n)});
  if(n.type==='Identifier'){
   const p=parent.get(n);const isKey=p&&((p.type==='MemberExpression'&&p.property===n&&!p.computed)||(['Property','MethodDefinition'].includes(p.type)&&p.key===n&&!p.computed&&!p.shorthand));
   const isDeclaration=p&&((p.type==='VariableDeclarator'&&p.id===n)||(isFunction(p)&&(p.id===n||p.params.includes(n))));
   if(!isKey&&!isDeclaration){
    const b=resolve(n.name,ownerScope.get(n));
    if(b&&!b.ambiguous&&(b.identifierBytes.start<row.functionBytes.start||b.identifierBytes.end>row.functionBytes.end))captures.set(b.id,{name:n.name,bindingId:b.id,declarationBytes:b.sourceBytes});
   }
  }
  for(const[k,v]of Object.entries(n)){
   if(k==='start'||k==='end')continue;
   if(Array.isArray(v)){for(const x of v)if(x&&typeof x.type==='string')todo.push(x);}
   else if(v&&typeof v.type==='string')todo.push(v);
  }
 }
 row.captures=[...captures.values()].sort((a,b)=>a.bindingId.localeCompare(b.bindingId));
};
for(const fn of functions){const row=methodByFunction.get(fn);if(row)bodyFacts(fn,row);}
const functionById=new Map(functions.filter(fn=>methodByFunction.has(fn)).map(fn=>[methodByFunction.get(fn).id,fn]));
const mode=process.argv[2]||'index';let selected=[],constructors=[];
if(mode==='draft-stream'||mode==='module-stream'){
 const streamBudget=(raw.length>8*1024**2 ? 2 : 1)*1024**3;
 let total=0;const send=row=>{const line=JSON.stringify(row,(_,v)=>typeof v==='bigint'?{unsupportedBigInt:v.toString()}:v)+'\n';total+=Buffer.byteLength(line);if(total>streamBudget)throw Error('CODE_DRAFT_STREAM_BUDGET');fs.writeSync(1,line);};
 const boundedNodes=(start,limit)=>{const todo=[start];let count=0;while(todo.length){const n=todo.pop();if(++count>limit)return count;for(const[k,v]of Object.entries(n)){if(k==='start'||k==='end')continue;if(Array.isArray(v)){for(const x of v)if(x&&typeof x.type==='string')todo.push(x);}else if(v&&typeof v.type==='string')todo.push(v);}}return count;};
 const functionIds=new WeakMap(),flattenedFunctions=new WeakSet(),packageIds=new WeakMap();let flattened=0,containers=0;
 for(const fn of functions){
  functionIds.set(fn,methodByFunction.get(fn)?.id||'function@'+offsets[fn.start]);
  if(mode==='draft-stream' && process.argv[3]==='--package-factories'){
   const call=parent.get(fn), statement=parent.get(call);
   if(call?.type==='CallExpression' && call.callee.type==='Identifier' && call.callee.name==='define' &&
      !resolve('define',ownerScope.get(call)) && call.arguments.length===2 && call.arguments[1]===fn &&
      literalString(call.arguments[0]) && fn.type==='FunctionExpression' && !fn.async && !fn.generator &&
      statement?.type==='ExpressionStatement' && parent.get(statement)===ast)packageIds.set(fn,call.arguments[0].value);
  }
  if(factoryClass.has(fn)){flattenedFunctions.add(fn);flattened++;}
  else if(!methodByFunction.has(fn)&&(packageIds.has(fn)||boundedNodes(fn,300000)>300000)){flattenedFunctions.add(fn);containers++;}
 }
 const moduleSelection=new Set();
 if(mode==='module-stream'){
  const request=JSON.parse(fs.readFileSync(process.argv[3],'utf8'));
  if(!Array.isArray(request)||!request.length||request.length>16||new Set(request).size!==request.length)throw Error('CODE_MODULE_SELECTION');
  for(const sid of request){const fn=functions.find(f=>functionIds.get(f)===sid);if(!fn||fn.body.type!=='BlockStatement')throw Error('CODE_MODULE_NOT_FOUND');moduleSelection.add(fn);}
 }
 const enclosingFunction=n=>{let fn=parent.get(n);while(fn&&!isFunction(fn))fn=parent.get(fn);return fn;};
 const emittedParent=n=>{let fn=enclosingFunction(n);while(fn&&flattenedFunctions.has(fn))fn=enclosingFunction(fn);return fn?functionIds.get(fn):null;};
 // Stable literal accessor definitions retain their source functions and IDs.
 // Runtime descriptor installation, computed keys and shadowed Object stay unknown.
 const accessorFunctions=new WeakMap(),propertyRows=[],propertyCandidates=[],propertyTodo=[ast];
 while(propertyTodo.length){
  const n=propertyTodo.pop();
  if(n.type==='CallExpression'&&property(n.callee)==='defineProperty'&&n.callee.object?.type==='Identifier'&&n.callee.object.name==='Object'&&!resolve('Object',ownerScope.get(n))&&n.arguments.length===3){
   const [target,label,descriptor]=n.arguments,name=literalString(label),stat=property(target)!=='prototype',receiver=stat?target:target.object;
   const b=receiver?.type==='Identifier'&&resolve(receiver.name,ownerScope.get(n)),fn=enclosingFunction(n),c=enclosingClass(n);
   if(name&&b&&!b.ambiguous&&!mutations.some(m=>m.bindingId===b.id)&&(!fn||factoryClass.has(fn))&&descriptor.type==='ObjectExpression'){
    const entries=descriptor.properties,seen=new Set();let valid=true;const accessors={};
    for(const entry of entries){const k=key(entry.key);if(entry.type!=='Property'||entry.computed||entry.kind!=='init'||seen.has(k)){valid=false;break;}seen.add(k);
     if(k==='get'||k==='set'){const f=entry.value;if(f.type!=='FunctionExpression'||f.async||f.generator||f.params.length!==(k==='get'?0:1)||f.params.some(p=>p.type!=='Identifier')){valid=false;break;}accessors[k]=f;}
     else if(!['enumerable','configurable'].includes(k)||!(entry.value.type==='Literal'&&typeof entry.value.value==='boolean'||entry.value.type==='UnaryExpression'&&entry.value.operator==='!'&&entry.value.argument.type==='Literal'&&[0,1].includes(entry.value.argument.value))){valid=false;break;}
    }
    if(valid&&(accessors.get||accessors.set))propertyCandidates.push({node:n,accessors,row:{id:'property@'+offsets[n.start],name,ownerAlias:receiver.name,ownerBindingId:b.id,classId:c&&[c.bindingId,c.constructorBindingId].includes(b.id)?c.id:null,static:stat,sourceBytes:range(n),sourceSha256:digest(n)}});
   }
  }
  for(const[k,v]of Object.entries(n)){if(k==='start'||k==='end')continue;if(Array.isArray(v)){for(const x of v)if(x&&typeof x.type==='string')propertyTodo.push(x);}else if(v&&typeof v.type==='string')propertyTodo.push(v);}
 }
 const propertyCounts=new Map();for(const {row}of propertyCandidates){const k=JSON.stringify([row.ownerBindingId,row.static,row.name]);propertyCounts.set(k,(propertyCounts.get(k)||0)+1);}
 for(const {row,accessors}of propertyCandidates){
  if(propertyCounts.get(JSON.stringify([row.ownerBindingId,row.static,row.name]))!==1)continue;
  for(const [kind,fn]of Object.entries(accessors)){row[kind+'FunctionId']=functionIds.get(fn);accessorFunctions.set(fn,{...row,accessor:kind});}
  propertyRows.push(row);
 }
 const prototypeOwners=new Set(methods.filter(m=>!m.static).map(m=>m.ownerBindingId).filter(Boolean));
 for(const row of propertyRows)if(!row.static)prototypeOwners.add(row.ownerBindingId);
 const receiverContracts=require('./sources/callback-receivers.cjs')({functions,parent,bindingOf:identifierBinding,mutations,property,range,digest});
 const boundCallbacks=new WeakMap();
 for(const fn of functions){
  const member=parent.get(fn),direct=member&&parent.get(member);
  if(property(member)==='call'&&member.object===fn&&direct?.type==='CallExpression'&&direct.callee===member&&direct.arguments[0]?.type==='ThisExpression'&&direct.arguments.length===fn.params.length+1){
   boundCallbacks.set(fn,{receiver:direct.arguments[0],contract:{helperBindingId:'literal.call@'+offsets[direct.start]},direct});continue;
  }
  const call=parent.get(fn);if(call?.type!=='CallExpression'||call.callee.type!=='Identifier')continue;
  const helper=identifierBinding(call.callee),contract=helper&&!helper.ambiguous&&receiverContracts.get(helper.id);
  const rule=contract?.bindings.find(r=>call.arguments[r.callbackIndex]===fn);
  if(rule&&call.arguments[rule.receiverIndex]?.type==='ThisExpression')boundCallbacks.set(fn,{receiver:call.arguments[rule.receiverIndex],contract});
 }
 const boundOwner=fn=>{const bound=boundCallbacks.get(fn);return bound?thisOwner(bound.receiver):null;};
 const thisOwner=n=>{
  let fn=enclosingFunction(n);while(fn?.type==='ArrowFunctionExpression')fn=enclosingFunction(fn);
  const m=fn&&methodByFunction.get(fn);
  if(m?.ownerBindingId)return {ownerBindingId:m.ownerBindingId,static:m.static,methodId:m.id};
  const accessor=fn&&accessorFunctions.get(fn);if(accessor)return {ownerBindingId:accessor.ownerBindingId,static:accessor.static};
  const bound=fn&&boundOwner(fn);if(bound)return {...bound,callbackReceiverEvidence:boundCallbacks.get(fn).contract.helperBindingId};
  if(fn){const c=enclosingClass(fn),b=fn.id&&identifierBinding(fn.id);if(b&&!b.ambiguous&&((c&&b.id===c.constructorBindingId)||prototypeOwners.has(b.id)))return{ownerBindingId:b.id,static:false,constructor:true};}
  return null;
 };
 const receiverAliases=new Map(),mutatedBindings=new Set(mutations.map(m=>m.bindingId).filter(Boolean));
 const bindingAliases=[];
 for(const b of bindings){
  const declaration=bindingNodes.get(b.id);
  if(declaration?.type!=='VariableDeclarator'||declaration.id.type!=='Identifier'||declaration.init?.type!=='Identifier'||mutatedBindings.has(b.id))continue;
  const target=identifierBinding(declaration.init);
  if(!target||target.ambiguous||target.id===b.id||mutatedBindings.has(target.id)||resolve(b.name,ownerScope.get(declaration))?.id!==b.id)continue;
  // Identity evidence only. Forward data initialization is not a stable value
  // alias; module execution and class-factory effects are still separate gates.
  if(target.kind!=='function' && target.sourceBytes.end>range(declaration).start)continue;
  bindingAliases.push({bindingId:b.id,targetBindingId:target.id,sourceBytes:range(declaration),sourceSha256:digest(declaration),
   initializationFunctionId:functionIds.get(enclosingFunction(declaration))??null,initializationStatus:'source_assignment_not_adopted'});
 }
 const valueOwners=new Set(bindings.filter(b=>{
  const declaration=bindingNodes.get(b.id);
  return !mutatedBindings.has(b.id)&&declaration?.type==='VariableDeclarator'&&declaration.init?.type==='ObjectExpression';
 }).map(b=>b.id));
 const nativeConstructors=new Map(),classByConstructor=new Map(classes.map(c=>[c.constructorBindingId,c]));
 for(const fn of functions){
  const b=fn.id&&identifierBinding(fn.id),c=b&&!b.ambiguous&&classByConstructor.get(b.id);
  if(!b||b.ambiguous||(!prototypeOwners.has(b.id)&&!c)||mutatedBindings.has(b.id)||c?.bindingMutations.length)continue;
  const contract=require('./sources/constructor-contract.cjs')(fn,{isFunction,identifierBinding});
  if(contract.lowering!=='zero_argument_native_forwarder')continue;
  nativeConstructors.set(b.id,b.id);if(c)nativeConstructors.set(c.bindingId,b.id);
 }
 let aliasChanged=true;
 while(aliasChanged){aliasChanged=false;for(const alias of bindingAliases){
  const owner=nativeConstructors.get(alias.targetBindingId);
  if(owner&&!nativeConstructors.has(alias.bindingId)){nativeConstructors.set(alias.bindingId,owner);aliasChanged=true;}
 }}
 for(const b of bindings){
  const declaration=bindingNodes.get(b.id);
  if(declaration?.type!=='VariableDeclarator'||mutatedBindings.has(b.id))continue;
  if(resolve(b.name,ownerScope.get(declaration))?.id!==b.id)continue;
  if(declaration.init?.type==='ThisExpression'){
   const owner=thisOwner(declaration.init);if(owner)receiverAliases.set(b.id,{...owner,after:declaration.init.end});
  }else if(declaration.init?.type==='NewExpression'&&declaration.init.callee.type==='Identifier'){
   const ctor=identifierBinding(declaration.init.callee),owner=ctor&&!ctor.ambiguous&&nativeConstructors.get(ctor.id);
   if(owner)receiverAliases.set(b.id,{ownerBindingId:owner,static:false,after:declaration.init.end,constructedInstance:true});
  }
 }
 const receiverOwner=n=>{
  if(n.type==='ThisExpression')return thisOwner(n);
  if(n.type==='Identifier'){const b=identifierBinding(n),alias=b&&!b.ambiguous&&receiverAliases.get(b.id);if(alias&&n.start>=alias.after)return alias;}
  return null;
 };
 const convert=n=>{
  if(Array.isArray(n))return n.map(convert);if(!n||typeof n!=='object')return n;
  if(moduleSelection.has(n))return {type:'SourceModuleFunctionReference',start:offsets[n.start],end:offsets[n.end],
   moduleFunctionId:functionIds.get(n),functionType:n.type,id:convert(n.id),sourceSha256:digest(n),params:convert(n.params),async:!!n.async,generator:!!n.generator};
  const out={};for(const[k,v]of Object.entries(n))if(k==='start'||k==='end')out[k]=offsets[v];else out[k]=convert(v);
  if(n.type==='Identifier'){const b=identifierBinding(n);out.bindingId=b&&!b.ambiguous?b.id:null;if(b?.ambiguous)out.bindingAmbiguous=true;if(b&&!b.ambiguous)out.bindingKind=b.kind;}
  if(strictWrites.has(n) && !out.bindingId && !out.bindingAmbiguous)out.strictGlobalWrite=true;
  if(n.type==='ThisExpression'){const owner=thisOwner(n);if(owner){out.thisOwnerBindingId=owner.ownerBindingId;out.thisStatic=owner.static;if(owner.callbackReceiverEvidence)out.thisOwnerEvidence=owner.callbackReceiverEvidence;}}
  if(n.type==='Identifier'){const owner=receiverOwner(n);if(owner){if(owner.constructedInstance)out.instanceOwnerBindingId=owner.ownerBindingId;else{out.thisAliasOwnerBindingId=owner.ownerBindingId;out.thisAliasStatic=owner.static;}}}
  if(n.type==='NewExpression'&&n.callee.type==='Identifier'){const b=identifierBinding(n.callee),owner=b&&!b.ambiguous&&nativeConstructors.get(b.id);if(owner)out.instanceOwnerBindingId=owner;}
  if(n.type==='CallExpression'&&property(n.callee)==='call'&&isFunction(n.callee.object)&&boundCallbacks.get(n.callee.object)?.direct===n&&boundOwner(n.callee.object))out.draftBoundLiteralCall=true;
  if(isFunction(n))out.draftFunctionId=functionIds.get(n)||'function@'+offsets[n.start];
  if(isFunction(n)){
   const own=n.id&&identifierBinding(n.id),p=parent.get(n),assigned=p?.type==='VariableDeclarator'&&p.init===n?identifierBinding(p.id):null;
   if([own,assigned].some(b=>b&&!b.ambiguous&&(prototypeOwners.has(b.id)||byClassBinding.has(b.id))))out.draftConstructorFunction=true;
  }
  return out;
 };
 const byClassBinding=new Map();for(const c of classes){byClassBinding.set(c.bindingId,c);byClassBinding.set(c.constructorBindingId,c);}
 const propertyKeys=new Set(propertyRows.map(r=>JSON.stringify([byClassBinding.get(r.ownerBindingId)?.id||r.ownerBindingId,r.static,r.name])));
 const isAccessor=(bid,stat,name)=>propertyKeys.has(JSON.stringify([byClassBinding.get(bid)?.id||bid,stat,name]));
 const knownOwners=new Set(methods.map(m=>m.ownerBindingId).filter(Boolean));for(const k of byClassBinding.keys())knownOwners.add(k);
 for(const row of propertyRows)knownOwners.add(row.ownerBindingId);
 const fieldContexts=new WeakMap();
 const fieldContext=n=>{const fn=enclosingFunction(n);if(!fn)return 'program';if(fieldContexts.has(fn))return fieldContexts.get(fn);const context=factoryClass.has(fn)?'class_factory':!methodByFunction.has(fn)&&flattenedFunctions.has(fn)?'module':'runtime_write';fieldContexts.set(fn,context);return context;};
 const fieldRows=[],fieldsTodo=[ast];
 while(fieldsTodo.length){
  const n=fieldsTodo.pop();
  // A direct write to a proven method/constructor receiver establishes storage.
  // Keep its initialization in the source method, including arrow lexical this.
  // Ordinary nested-function this and read-only guesses do not establish fields.
  if(n.type==='AssignmentExpression'&&n.operator==='='&&n.left.type==='MemberExpression'){
   const receiver=n.left.object,owner=receiverOwner(receiver),name=property(n.left);
   if(owner&&knownOwners.has(owner.ownerBindingId)&&name&&name!=='prototype'&&!isAccessor(owner.ownerBindingId,owner.static,name)){
    const c=byClassBinding.get(owner.ownerBindingId);
    const field={id:'field@'+offsets[n.start],name,ownerAlias:'this',ownerBindingId:owner.ownerBindingId,classId:c?.id??null,static:owner.static,
      initializationContext:'runtime_write',sourceBytes:range(n),sourceSha256:digest(n),declarationEvidence:receiver.type==='ThisExpression'?'direct_this_assignment':owner.constructedInstance?'immutable_constructed_instance_assignment':'immutable_this_alias_assignment'};
    fieldRows.push({field,node:n.right});
   }
  }
  if(n.type==='AssignmentExpression'&&n.operator==='='&&n.left.type==='MemberExpression'&&n.left.object.type==='Identifier'&&!receiverOwner(n.left.object)&&!isFunction(n.right)){
   const receiver=n.left.object,b=resolve(receiver.name,ownerScope.get(n)),name=property(n.left);
   if(b&&!b.ambiguous&&knownOwners.has(b.id)&&name&&name!=='prototype'&&!isAccessor(b.id,true,name)){
    const c=byClassBinding.get(b.id);const field={id:'field@'+offsets[n.start],name,ownerAlias:receiver.name,ownerBindingId:b.id,classId:c?.id??null,static:true,initializationContext:fieldContext(n),sourceBytes:range(n),sourceSha256:digest(n)};
    fieldRows.push({field,node:n.right});
   }
  }
  for(const[k,v]of Object.entries(n)){if(k==='start'||k==='end')continue;if(Array.isArray(v)){for(const x of v)if(x&&typeof x.type==='string')fieldsTodo.push(x);}else if(v&&typeof v.type==='string')fieldsTodo.push(v);}
 }
 const functionRows=[];
 for(const fn of functions){
  if(flattenedFunctions.has(fn))continue;
  const existing=methodByFunction.get(fn),c=enclosingClass(fn);
  const binding=fn.id&&identifierBinding(fn.id),constructorOwner=binding&&!binding.ambiguous&&prototypeOwners.has(binding.id)?binding.id:null;
  const method=existing?{...existing}:{id:functionIds.get(fn),name:fn.id?.name||'Function'+offsets[fn.start],classId:constructorOwner&&c?.constructorBindingId!==constructorOwner?null:c?.id??null,
    ownerAlias:constructorOwner?fn.id.name:c?.constructorAlias??null,ownerBindingId:constructorOwner,static:false,sourceBytes:range(fn),functionBytes:range(fn),sourceSha256:digest(fn),bodySha256:digest(fn.body),parameters:fn.params.map(n=>({name:n.type==='Identifier'?n.name:null,binding:n.type})),async:!!fn.async,generator:!!fn.generator,calls:[],captures:[],writes:[]};
  const accessor=accessorFunctions.get(fn);if(accessor)Object.assign(method,{ownerAlias:accessor.ownerAlias,ownerBindingId:accessor.ownerBindingId,classId:accessor.classId,static:accessor.static,accessorPropertyId:accessor.id});
  if(!existing&&binding&&!binding.ambiguous&&(constructorOwner||c?.constructorBindingId===binding.id)){
   method.constructorContract=require('./sources/constructor-contract.cjs')(fn,{isFunction,identifierBinding});
  }
  const bound=boundOwner(fn);if(bound&&!existing&&!accessor)Object.assign(method,{ownerBindingId:bound.ownerBindingId,classId:byClassBinding.get(bound.ownerBindingId)?.id??null,static:bound.static,callbackReceiverEvidence:boundCallbacks.get(fn).contract.helperBindingId});
  method.parentFunctionId=emittedParent(fn);method.lexicalParentFunctionId=enclosingFunction(fn)?functionIds.get(enclosingFunction(fn)):null;
  method.functionType=fn.type;
  if(!existing)bodyFacts(fn,method);
  if(fn.type==='FunctionDeclaration'&&binding&&!binding.ambiguous&&!method.ownerBindingId&&!method.classId&&!method.parentFunctionId&&!knownOwners.has(binding.id)&&!mutatedBindings.has(binding.id)&&method.factsCoverage!=='deferred-method-node-budget'){
   const todo=[fn.body];let usesThis=false;while(todo.length){const n=todo.pop();
    // An ordinary nested function owns its receiver; only arrows can make the
    // enclosing helper depend on this. Unsupported nested frames stay explicit
    // in the renderer, rather than borrowing the enclosing receiver.
    if(isFunction(n)&&n.type!=='ArrowFunctionExpression')continue;
    if(n.type==='ThisExpression'){usesThis=true;break;}for(const[k,v]of Object.entries(n)){if(k==='start'||k==='end')continue;if(Array.isArray(v)){for(const x of v)if(x&&typeof x.type==='string')todo.push(x);}else if(v&&typeof v.type==='string')todo.push(v);}}
   if(!usesThis)method.directCallableBindingId=binding.id;
  }
  functionRows.push({fn,method,kind:existing?'indexed_method':'auxiliary_function'});
 }
 // Close direct-call dependencies, including mutual recursion. Captured data,
 // callable values and missing helpers cannot be supplied by invented globals.
 const callableRows=new Map(functionRows.filter(r=>r.method.directCallableBindingId).map(r=>[r.method.directCallableBindingId,r]));
 for(const [bid,{fn,method}]of callableRows){
  const captures=new Set(method.captures.map(r=>r.bindingId)),todo=[fn.body];let valid=true;
  while(todo.length&&valid){const n=todo.pop();if(n.type==='Identifier'&&captures.has(identifierBinding(n)?.id)){const p=parent.get(n);if(p?.type!=='CallExpression'||p.callee!==n){valid=false;break;}}
   for(const[k,v]of Object.entries(n)){if(k==='start'||k==='end')continue;if(Array.isArray(v)){for(const x of v)if(x&&typeof x.type==='string')todo.push(x);}else if(v&&typeof v.type==='string')todo.push(v);}
  }
  if(!valid)callableRows.delete(bid);
 }
 let closureChanged=true;while(closureChanged){closureChanged=false;for(const [bid,{method}]of callableRows)if(method.captures.some(c=>!callableRows.has(c.bindingId))){callableRows.delete(bid);closureChanged=true;}}
 for(const {method}of functionRows)if(method.directCallableBindingId){if(callableRows.has(method.directCallableBindingId))method.static=true;else delete method.directCallableBindingId;}
 const metadataKeys=['id','name','classId','ownerAlias','ownerBindingId','static','sourceBytes','sourceSha256','functionBytes','parentFunctionId','lexicalParentFunctionId','directCallableBindingId','constructorContract','parameters','functionType'];
 const moduleDefinitions=[...moduleSelection].map(fn=>{
  let ancestor=enclosingFunction(fn);while(ancestor&&!moduleSelection.has(ancestor))ancestor=enclosingFunction(ancestor);
  const owned=bindings.filter(b=>{let s=scopes[b.scope];while(s&&s.kind!=='function')s=s.parent===null?null:scopes[s.parent];return s&&s.sourceBytes.start===range(fn).start;});
  return {id:functionIds.get(fn),name:fn.id?.name||'Module'+offsets[fn.start],sourceBytes:range(fn),sourceSha256:digest(fn),
   parentModuleId:ancestor?functionIds.get(ancestor):null,lexicalParentFunctionId:enclosingFunction(fn)?functionIds.get(enclosingFunction(fn)):null,params:convert(fn.params),functionIdentifier:convert(fn.id),bodyBytes:range(fn.body),bindings:owned,
   astType:fn.type,async:!!fn.async,generator:!!fn.generator,statementCount:fn.body.body.length};
 });
 // Host surface: every reference to an identifier that no source declaration binds, with the
 // member path it is used through. Rows are [byteOffset, path, kind]; nothing is resolved here.
 const hostReferences=[];
 {
  const skipKeys=new Set(['type','start','end','loc','range','raw','regex','directive']),pending=[ast];let visited=0;
  while(pending.length){
   const n=pending.pop();if(++visited>3000000)break;
   if(n.type==='Identifier'){
    const p=parent.get(n);
    const label=p&&(p.type==='LabeledStatement'||p.type==='BreakStatement'||p.type==='ContinueStatement')&&p.label===n;
    const key=p&&(p.type==='MethodDefinition'||p.type==='PropertyDefinition')&&p.key===n&&!p.computed;
    const member=p&&((p.type==='MemberExpression'&&p.property===n&&!p.computed)||(p.type==='Property'&&p.key===n&&!p.computed&&!p.shorthand));
    if(!label&&!key&&!member&&!identifierBinding(n)){
     const path=[n.name];let current=n,owner=parent.get(n);
     while(owner&&owner.type==='MemberExpression'&&owner.object===current&&!owner.computed&&owner.property.type==='Identifier'&&path.length<4){
      path.push(owner.property.name);current=owner;owner=parent.get(owner);
     }
     const kind=!owner?'read':owner.type==='CallExpression'&&owner.callee===current?'call':owner.type==='NewExpression'&&owner.callee===current?'new'
      :(owner.type==='AssignmentExpression'&&owner.left===current)||(owner.type==='UpdateExpression'&&owner.argument===current)?'write'
      :owner.type==='UnaryExpression'&&owner.operator==='typeof'&&current===n?'typeof':'read';
     hostReferences.push([offsets[n.start],path.join('.'),kind]);
    }
    continue;
   }
   for(const k in n){
    if(skipKeys.has(k))continue;const v=n[k];
    if(Array.isArray(v)){for(let i=v.length-1;i>=0;i--)if(v[i]&&typeof v[i].type==='string')pending.push(v[i]);}
    else if(v&&typeof v.type==='string')pending.push(v);
   }
  }
 }
 // A factory declaration alone does not establish which module the source starts.
 const program = ast.body.filter(s => s.type !== 'EmptyStatement');
 const requires = program.map(s => s.type === 'ExpressionStatement' && s.expression)
   .filter(c => c?.type === 'CallExpression' && c.callee.type === 'Identifier' && c.callee.name === 'require');
 const entry = requires.length === 1 && program.at(-1)?.expression === requires[0] ? requires[0] : null;
 const entryId = entry && !resolve('require', ownerScope.get(entry)) && entry.arguments.length === 1 && literalString(entry.arguments[0]);
 send({record:'header',schemaVersion:1,source:{sha256:hash(raw),bytes:raw.length},sourceExecuted:false,hostReferences,
  ...(entryId && process.argv[3] === '--package-factories' ? {packageEntry:{packageId:entryId,sourceBytes:range(entry),sha256:digest(entry)}} : {}),
  summary:{astNodes:nodes,classes:classes.length,methods:methods.length,functions:functions.length},classes,registrations,
  draftDeclarations:functionRows.map(({method,kind})=>({...Object.fromEntries(metadataKeys.map(k=>[k,method[k]])),kind})),
  draftFields:fieldRows.map(r=>r.field),draftProperties:propertyRows,draftReceiverContracts:[...receiverContracts.values()],draftMutatedBindings:[...new Set(mutations.map(m=>m.bindingId).filter(Boolean))],draftValueOwners:[...valueOwners],draftBindingAliases:bindingAliases,
  ...(mode==='module-stream'?{moduleEnvironments:moduleDefinitions}:{draftModuleCandidates:functions.filter(fn=>flattenedFunctions.has(fn)&&!factoryClass.has(fn)).map(fn=>({id:functionIds.get(fn),sourceBytes:range(fn),sourceSha256:digest(fn),isContainer:true,packageId:packageIds.get(fn)}))})});
 if(mode==='module-stream'){
  let count=0;
  for(const fn of moduleSelection){for(let index=0;index<fn.body.body.length;index++){
   const statement=fn.body.body[index],value=convert(statement);
   send({record:'module-part',moduleId:functionIds.get(fn),index,sourceBytes:range(statement),sourceSha256:digest(statement),ast:value,
    placement:statement.type==='FunctionDeclaration'?'hoisted_declaration':'source_order',sourceExecuted:false});count++;
  }}
  send({record:'footer',modules:moduleSelection.size,parts:count,sourceExecuted:false});process.exit(0);
 }
 const structure=require('./sources/module-structure.cjs')({ast,functions,bindings,parent,ownerScope,identifierBinding,bindingNodes,methodByFunction,
  factoryClass,flattenedFunctions,functionIds,mutations,range,digest,isFunction,property,methods,valueOwners});
 for(const section of ['functions','modules','initializations','environments']){
  for(let start=0;start<structure[section].length;start+=512)send({record:'structure',schemaVersion:1,section,rows:structure[section].slice(start,start+512),sourceExecuted:false});
 }
 for(const{field,node}of fieldRows){const value=boundedNodes(node,100000)>100000?{type:'UnsupportedDraftFragment',start:offsets[node.start],end:offsets[node.end],reason:'Large field initializer retained for repair'}:convert(node);send({record:'field',field,ast:value});}
 for(const{fn,method,kind}of functionRows){
  let astRow;
  if(kind==='indexed_method'&&boundedNodes(fn,300000)>300000){
   astRow={type:fn.type,start:offsets[fn.start],end:offsets[fn.end],draftFunctionId:method.id,params:convert(fn.params),body:{type:'BlockStatement',start:offsets[fn.body.start],end:offsets[fn.body.end],body:fn.body.body.map(n=>boundedNodes(n,100000)>100000?{type:'UnsupportedDraftFragment',start:offsets[n.start],end:offsets[n.end],reason:'Large source fragment retained locally; other statements continue'}:convert(n))}};
  }else astRow=convert(fn);
  let record={record:'function',kind,method,ast:astRow};
  if(Buffer.byteLength(JSON.stringify(record))>64*1024*1024)record={record:'function',kind,method,ast:null,diagnostic:'AST fragment exceeds64MiB; exact source is retained for local transcription'};
  send(record);
 }
 send({record:'footer',functionsEmitted:functionRows.length,classFactoriesFlattened:flattened,moduleContainersFlattened:containers,staticFields:fieldRows.length,indexedMethods:methods.length,sourceExecuted:false});process.exit(0);
}

if(mode==='methods'){
 const request=JSON.parse(fs.readFileSync(process.argv[3],'utf8'));
 if(!Array.isArray(request)||request.length>256||new Set(request).size!==request.length)throw Error('CODE_METHOD_SELECTION');
 selected=request.map(id=>{const method=methods.find(m=>m.id===id),fn=functionById.get(id);if(!method||!fn)throw Error('CODE_METHOD_NOT_FOUND');return{method,ast:fn};});
}
if(mode==='methods'){
 const convert=n=>{
  if(Array.isArray(n))return n.map(convert);
  if(!n||typeof n!=='object')return n;
  const out={};for(const[k,v]of Object.entries(n))if(k==='start'||k==='end')out[k]=offsets[v];else out[k]=convert(v);
  if(n.type==='Identifier'){
   const b=identifierBinding(n);out.bindingId=b&&!b.ambiguous?b.id:null;
   if(b?.ambiguous)out.bindingAmbiguous=true;
   if(strictWrites.has(n) && !b)out.strictGlobalWrite=true;
  }
  return out;
 };
 selected=selected.map(row=>({method:row.method,ast:convert(row.ast)}));
 const classIds=new Set(selected.map(r=>r.method.classId));
 constructors=classes.filter(c=>classIds.has(c.id)).map(c=>{
  const fn=functions.find(f=>f.type==='FunctionDeclaration'&&range(f).start===c.constructorDeclarationBytes.start&&range(f).end===c.constructorDeclarationBytes.end);
  if(!fn)throw Error('CODE_CONSTRUCTOR_IDENTITY');
  return {classId:c.id,sourceBytes:range(fn),sourceSha256:digest(fn),ast:convert(fn)};
 });
}
const selectedIds=new Set(selected.map(r=>r.method.id));
const selectedRanges=selected.map(r=>r.method.functionBytes),selectedCaptures=new Set(selected.flatMap(r=>r.method.captures.map(c=>c.bindingId)));
const exportBindings=mode==='methods'?bindings.filter(b=>selectedCaptures.has(b.id)||selectedRanges.some(r=>r.start<=b.identifierBytes.start&&b.identifierBytes.end<=r.end)):bindings;
const report={schemaVersion:1,kind:'javascript-code-graph-v1',source:{sha256:hash(raw),bytes:raw.length},sourceExecuted:false,astOffsets:'utf8-bytes',
 summary:{astNodes:nodes,scopes:scopes.length,bindings:bindings.length,classes:classes.length,methods:methods.length,functions:functions.length},
 scopes:mode==='methods'?[]:scopes.map(({names,...s})=>s),bindings:exportBindings,classes,methods:mode==='methods'?methods.filter(m=>selectedIds.has(m.id)):methods,selected,constructors,mutations,registrations,
 methodInventory:mode==='methods'?methods.map(m=>({id:m.id,name:m.name,classId:m.classId,static:m.static,sourceBytes:m.sourceBytes,sourceSha256:m.sourceSha256,parameterCount:m.parameters.length})):undefined,
 limitations:['Lexical binding is not proof of initialization/order, runtime type or method behavior.','Dynamic property names and ambiguous/mutated bindings require a typed semantic contract.','Only constructor-returning literal IIFE classes are grouped here; other methods remain ungrouped evidence.']};
process.stdout.write(JSON.stringify(report,(_,v)=>typeof v==='bigint'?{unsupportedBigInt:v.toString()}:v));
