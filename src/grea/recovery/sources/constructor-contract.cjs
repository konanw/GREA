'use strict';
// A native C# constructor can ignore primitive/this returns, but cannot implement
// JS's returned-object replacement. Keep that case explicit for factory lowering.
module.exports=function(fn,{isFunction,identifierBinding}){
 const reasons=new Set(),stack=[fn.body];
 if(fn.async||fn.generator)reasons.add('async_or_generator');
 if(fn.params.length)reasons.add('argument_contract_pending');
 const returnIsInstanceOrPrimitive=n=>{
  if(!n||n.type==='ThisExpression'||n.type==='Literal'&&!n.regex&&!n.bigint)return true;
  if(n.type==='UnaryExpression'&&n.operator==='void')return true;
  if(n.type==='SequenceExpression')return returnIsInstanceOrPrimitive(n.expressions.at(-1));
  if(n.type==='ConditionalExpression')return returnIsInstanceOrPrimitive(n.consequent)&&returnIsInstanceOrPrimitive(n.alternate);
  return false;
 };
 while(stack.length){const n=stack.pop();if(isFunction(n))continue;
  if(n.type==='ReturnStatement'&&!returnIsInstanceOrPrimitive(n.argument))reasons.add('returned_object_or_unknown');
  if(n.type==='Identifier'&&n.name==='arguments'&&!identifierBinding(n))reasons.add('arguments_contract_pending');
  if(n.type==='MetaProperty'||n.type==='WithStatement')reasons.add('dynamic_constructor_context');
  for(const[k,v]of Object.entries(n)){if(k==='start'||k==='end')continue;
   if(Array.isArray(v)){for(const x of v)if(x&&typeof x.type==='string')stack.push(x);}
   else if(v&&typeof v.type==='string')stack.push(v);
  }
 }
 return {kind:'source_constructor',lowering:reasons.size?'blocked':'zero_argument_native_forwarder',
  blockers:[...reasons].sort(),bodyKeptInSourceMethod:true,returnedObjectReplacement:false};
};
