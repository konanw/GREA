'use strict';

// Infer only the receiver of a literal callback, not the helper's behavior.
// All references to its parameter must be bound call/apply invocations, or the
// narrow iterator-result reassignment used by transpiled async helpers. No
// helper names, source execution, or engine runtime are involved.
module.exports = function callbackReceivers({functions, parent, bindingOf, mutations, property, range, digest}) {
 const contracts = new Map();
 const writes = new Map();
 for (const m of mutations) {
  if (!writes.has(m.bindingId)) writes.set(m.bindingId, []);
  writes.get(m.bindingId).push(m);
 }
 for (const fn of functions) {
  if (fn.type !== 'FunctionDeclaration' || !fn.id || fn.params.length < 2 || fn.params.length > 8 || fn.params.some(p => p.type !== 'Identifier')) continue;
  const helper = bindingOf(fn.id);
  if (!helper || helper.ambiguous || writes.has(helper.id)) continue;
  const parameters = fn.params.map(bindingOf);
  if (parameters.some(b => !b || b.ambiguous)) continue;
  const indices = new Map(parameters.map((b, i) => [b.id, i]));
  const refs = new Map(parameters.map(b => [b.id, []]));
  const todo = [fn.body]; let visited = 0, indirectAccess = false;
  while (todo.length && ++visited <= 10000) {
   const n = todo.pop();
   if (n.type === 'WithStatement' || n.type === 'Identifier' && ['arguments','eval'].includes(n.name)) indirectAccess = true;
   if (n.type === 'Identifier') {
    const b = bindingOf(n);
    if (b && refs.has(b.id)) refs.get(b.id).push(n);
   }
   for (const [k,v] of Object.entries(n)) {
    if (k === 'start' || k === 'end') continue;
    if (Array.isArray(v)) { for (const x of v) if (x && typeof x.type === 'string') todo.push(x); }
    else if (v && typeof v.type === 'string') todo.push(v);
   }
  }
  if (todo.length || indirectAccess) continue;
  const bindings = [];
  for (const [callbackId, uses] of refs) {
   let receiverId = null, invocations = 0, valid = true;
   const replacements = [], iteratorUses = [];
   for (const id of uses) {
    const member = parent.get(id), call = member && parent.get(member);
    if (member?.type === 'AssignmentExpression' && member.left === id && member.operator === '=') {
     const right = member.right;
     if (right.type === 'CallExpression' && property(right.callee) === 'apply' && right.callee.object?.type === 'Identifier' && bindingOf(right.callee.object)?.id === callbackId) {
      replacements.push(member); continue;
     }
    }
    if (member?.type !== 'MemberExpression' || member.object !== id || call?.type !== 'CallExpression' || call.callee !== member) { valid = false; break; }
    const name = property(member);
    if (['next','throw','return'].includes(name)) { iteratorUses.push(call); continue; }
    if (!['call','apply'].includes(name) || call.arguments[0]?.type !== 'Identifier') { valid = false; break; }
    const receiver = bindingOf(call.arguments[0]);
    if (!receiver || receiver.ambiguous || !indices.has(receiver.id) || receiver.id === callbackId || writes.has(receiver.id) || receiverId && receiver.id !== receiverId) { valid = false; break; }
    receiverId = receiver.id; invocations++;
   }
   const actualWrites = writes.get(callbackId) || [];
   if (actualWrites.length !== replacements.length || replacements.length > 1 || iteratorUses.length && replacements.length !== 1) valid = false;
   if (valid && invocations && receiverId) bindings.push({callbackIndex: indices.get(callbackId), receiverIndex: indices.get(receiverId)});
  }
  if (bindings.length) contracts.set(helper.id, {helperBindingId:helper.id, sourceBytes:range(fn), sourceSha256:digest(fn), bindings});
 }
 return contracts;
};
