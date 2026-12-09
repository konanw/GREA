"""Narrow lexical witnesses reused by inference and lowering."""
from grea.recovery.code.js.code_semantics import walk, property_name


def map_lookup_present(ast, call):
    """map.get(keys[i]) within a forward counted traversal of its own key copy.

    Reject aliases/escapes/mutation of map, key list or induction variable.
    Comparator must be pure; source maps exclude null values by typed contract.
    """
    callee=call.get('callee',{});args=call.get('arguments',[])
    if property_name(callee)!='get' or len(args)!=1:return False
    receiver=callee['object'];key=args[0];binding=receiver.get('bindingId')
    if not binding or key.get('type')!='MemberExpression' or not key.get('computed'):return False
    keys=key['object'].get('bindingId');index=key['property'].get('bindingId')
    if not keys or not index:return False
    nodes=list(walk(ast));decls=[n for n in nodes if n.get('type')=='VariableDeclarator' and n['id'].get('bindingId')==keys]
    if len(decls)!=1:return False
    init=decls[0].get('init',{})
    if init.get('type')=='CallExpression' and property_name(init.get('callee',{}))=='sort':
        if any(n.get('type') in ('CallExpression','AssignmentExpression','UpdateExpression','NewExpression','ThisExpression') for n in walk(init['arguments'])):return False
        init=init['callee']['object']
    if init.get('type')!='CallExpression' or property_name(init.get('callee',{}))!='from':return False
    array=init['callee']['object']
    if array.get('name')!='Array' or array.get('bindingId') or len(init['arguments'])!=1:return False
    getkeys=init['arguments'][0]
    if getkeys.get('type')!='CallExpression' or property_name(getkeys.get('callee',{}))!='keys' or getkeys['arguments'] or getkeys['callee']['object'].get('bindingId')!=binding:return False
    loops=[n for n in nodes if n.get('type')=='ForStatement' and n['start']<=call['start']<n['end']]
    matched=None
    for loop in loops:
        start=loop.get('init') or {};test=loop.get('test') or {};step=loop.get('update') or {}
        ds=[d for d in start.get('declarations',[]) if d['id'].get('bindingId')==index]
        if len(ds)==1 and ds[0]['id'].get('bindingId')==index and ds[0].get('init',{}).get('value')==0 and test.get('operator')=='<' and test.get('left',{}).get('bindingId')==index and property_name(test.get('right',{}))=='length' and test['right']['object'].get('bindingId')==keys and step.get('operator')=='++' and step.get('argument',{}).get('bindingId')==index:matched=loop
    if not matched or sum(n.get('type')=='VariableDeclarator' and n['id'].get('bindingId')==index for n in nodes)!=1:return False
    def check(n,parent=None,slot=None):
        if isinstance(n,list):return all(check(x,parent,slot) for x in n)
        if not isinstance(n,dict):return True
        if n.get('type')=='MemberExpression' and n.get('object',{}).get('bindingId')==keys and parent and ((parent.get('type')=='AssignmentExpression' and slot=='left') or parent.get('type') in ('UpdateExpression','UnaryExpression')):return False
        if n.get('type')=='Identifier' and n.get('bindingId') in (binding,keys,index):
            b=n['bindingId'];kind=parent.get('type') if parent else None
            if kind in ('FunctionExpression','FunctionDeclaration') and slot=='params':pass
            elif kind=='VariableDeclarator' and slot=='id':pass
            elif b==binding and kind=='MemberExpression' and slot=='object' and property_name(parent) in ('get','keys'):pass
            elif b==keys and kind=='MemberExpression' and slot=='object' and (parent.get('computed') or property_name(parent)=='length'):pass
            elif b==index and kind=='UpdateExpression' and parent is matched['update']:pass
            elif b==index and kind not in ('AssignmentExpression','UpdateExpression'):pass
            else:return False
        return all(check(v,n,k) for k,v in n.items() if isinstance(v,(dict,list)))
    return check(ast)
