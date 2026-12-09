'use strict';
// Source identities and lexical edges only. No source evaluation or guessed types.
module.exports=function(ctx){
 const {ast,functions,bindings,parent,ownerScope,identifierBinding,bindingNodes,methodByFunction,
  factoryClass,flattenedFunctions,functionIds,mutations,range,digest,isFunction,property}=ctx;
 const lexicalParent=n=>{let p=parent.get(n);while(p&&!isFunction(p))p=parent.get(p);return p;};
 const id=fn=>fn?functionIds.get(fn):null;
 const functionBinding=fn=>{
  if(fn.id)return identifierBinding(fn.id);
  const p=parent.get(fn);return p?.type==='VariableDeclarator'&&p.init===fn?identifierBinding(p.id):null;
 };
 const owners=new Set(ctx.methods.filter(m=>!m.static).map(m=>m.ownerBindingId).filter(Boolean));
 for(const fn of functions){const c=factoryClass.get(fn);if(c)owners.add(c.constructorBindingId);}
 const mutated=new Set(mutations.map(m=>m.bindingId));
 const rows=[],moduleRows=[],initializations=[];
 const moduleId=fn=>fn?'module:'+id(fn):'module:program';
 const moduleFunctions=new Set(functions.filter(fn=>{
  const p=parent.get(fn);return p?.type==='CallExpression'&&p.callee===fn;
 }));
 const enclosingModule=n=>{let fn=lexicalParent(n);while(fn&&!moduleFunctions.has(fn))fn=lexicalParent(fn);return moduleId(fn);};
 const ownNodes=fn=>{
  const output=[],stack=[fn.body];
  while(stack.length){const n=stack.pop();output.push(n);if(isFunction(n))continue;
   for(const[k,v]of Object.entries(n)){if(k==='start'||k==='end')continue;
    if(Array.isArray(v)){for(let i=v.length-1;i>=0;i--)if(v[i]&&typeof v[i].type==='string')stack.push(v[i]);}
    else if(v&&typeof v.type==='string')stack.push(v);
   }
  }return output;
 };
 for(const fn of functions){
  const b=functionBinding(fn),m=methodByFunction.get(fn),factory=factoryClass.get(fn),outer=lexicalParent(fn),p=parent.get(fn);
  let role=m?(m.static?'static_member':'prototype_member'):b&&owners.has(b.id)?'constructor':factory?'class_factory':moduleFunctions.has(fn)?'immediate_factory':fn.type==='ArrowFunctionExpression'?'lexical_closure':fn.type==='FunctionDeclaration'?'function_declaration':'function_value';
  if(m&&ctx.valueOwners.has(m.ownerBindingId))role='object_member';
  const captures=new Set(),free=new Set(),calls=[],writes=new Set(),uses=[];let dynamicThis=false;
  for(const n of ownNodes(fn)){
   if(n.type==='ThisExpression')dynamicThis=true;
   if(n.type==='Identifier'){
    const q=parent.get(n),binding=identifierBinding(n);
    const nonReference=q&&((q.type==='MemberExpression'&&q.property===n&&!q.computed)||
     ((q.type==='Property'||q.type==='MethodDefinition')&&q.key===n&&!q.computed&&!q.shorthand)||
     (q.type==='VariableDeclarator'&&q.id===n)||(isFunction(q)&&(q.id===n||q.params.includes(n)))||
     ((q.type==='BreakStatement'||q.type==='ContinueStatement'||q.type==='LabeledStatement')&&q.label===n));
    if(nonReference)continue;
    if(binding&&!binding.ambiguous){if(binding.identifierBytes.start<range(fn).start||binding.identifierBytes.end>range(fn).end)captures.add(binding.id);}
    else if(!binding)free.add(n.name);
   }
   if(n.type==='CallExpression'||n.type==='NewExpression'){
    const callee=n.callee;const receiver=callee?.type==='MemberExpression'?callee.object:callee;
    const bid=receiver?.type==='Identifier'?identifierBinding(receiver):null;
    calls.push({kind:n.type==='NewExpression'?'construct':'call',bindingId:bid&&!bid.ambiguous?bid.id:null,
     member:callee?.type==='MemberExpression'?property(callee):null,argumentCount:n.arguments.length,sourceBytes:range(n)});
   }
   if((n.type==='AssignmentExpression'||n.type==='UpdateExpression')&&(n.left||n.argument)?.type==='Identifier'){
    const v=identifierBinding(n.left||n.argument);if(v&&!v.ambiguous)writes.add(v.id);
   }
  }
  if(b&&!b.ambiguous)uses.push(b.id);
  if(factory)uses.push(factory.bindingId);
  // A decorated return is recorded as a factory candidate; it is not silently
  // flattened. Initialization and return expressions still require lowering.
  let returnedConstructor=null;
  if(moduleFunctions.has(fn)&&fn.body.type==='BlockStatement'){
   const returns=fn.body.body.filter(n=>n.type==='ReturnStatement');
   if(returns.length===1){let value=returns[0].argument;if(value?.type==='SequenceExpression')value=value.expressions.at(-1);
    if(value?.type==='AssignmentExpression'&&value.operator==='=')value=value.left;
    const result=value?.type==='Identifier'?identifierBinding(value):null;
    if(result&&!result.ambiguous&&owners.has(result.id))returnedConstructor=result.id;
   }
  }
  if(returnedConstructor&&!factory)role='constructor_factory_candidate';
  rows.push({id:id(fn),role,sourceBytes:range(fn),sourceSha256:digest(fn),bindingIds:uses,
   lexicalParentFunctionId:id(outer),moduleId:enclosingModule(fn),environmentScopeId:ownerScope.get(fn).id,
   ownerBindingId:m?.ownerBindingId??(role==='constructor'?b.id:null),classId:m?.classId??factory?.id??null,
   returnedConstructorBindingId:returnedConstructor,flattened:flattenedFunctions.has(fn),
   captures:[...captures].sort(),freeNames:[...free].sort(),writes:[...writes].sort(),calls,
   receiver:fn.type==='ArrowFunctionExpression'?'lexical':dynamicThis?'dynamic':'unused',
   async:!!fn.async,generator:!!fn.generator});
 }
 for(const fn of [null,...moduleFunctions]){
  const node=fn||ast,body=fn?.body||ast,statements=body.body||[];
  moduleRows.push({id:moduleId(fn),functionId:id(fn),kind:fn?'literal_immediate_function':'program',
   sourceBytes:range(node),sourceSha256:digest(node),parentModuleId:fn?enclosingModule(fn):null,
   initializationIds:statements.map(n=>'init@'+range(n).start)});
  for(let i=0;i<statements.length;i++){const n=statements[i];initializations.push({id:'init@'+range(n).start,moduleId:moduleId(fn),order:i,
   kind:n.type,sourceBytes:range(n),sourceSha256:digest(n),placement:n.type==='FunctionDeclaration'?'hoisted_declaration':'source_order',lowering:'unplanned'});}
 }
 const captured=new Set(rows.flatMap(r=>r.captures));
 const environments=bindings.filter(b=>captured.has(b.id)).map(b=>({bindingId:b.id,scopeId:b.scope,kind:b.kind,
  name:b.name,sourceBytes:b.sourceBytes,identifierBytes:b.identifierBytes,declarationSha256:b.declarationSha256,
  mutable:mutated.has(b.id),declarationFunctionId:id(lexicalParent(bindingNodes.get(b.id)))}));
 return {schemaVersion:1,kind:'javascript-module-structure',sourceExecuted:false,functions:rows,modules:moduleRows,initializations,environments};
};
