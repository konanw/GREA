"""Callback receiver inference must follow source bindings, not helper names."""
from grea.recovery.code.js.code_graph import draft_records
from grea.recovery.code.js.code_drafts import prepare


def test_nested_bound_callbacks_preserve_owner_and_original_source_ids(tmp_path):
    source=tmp_path/'callbacks.js'
    source.write_text('''function invoke(ctx,cb){return cb.call(ctx);}
function advance(ctx,cb){return cb.call(ctx,1);}
var Rules=(function(){function C(){}
C.prototype.run=function(){return invoke(this,function(){return advance(this,function(step){this.total=step+3;return this.total;});});};
C.prototype.read=function(){return this.total;};return C;})();''')
    rows=list(draft_records(source));header=rows[0]
    assert len(header['draftReceiverContracts'])==2
    assert {r['name'] for r in header['draftFields']}=={'total'}
    declared=next(r for r in header['draftFields'] if r['name']=='total')
    bound=[r['method'] for r in rows if r.get('record')=='function' and r['method'].get('callbackReceiverEvidence')]
    assert len(bound)==2 and all(r['ownerBindingId']==declared['ownerBindingId'] for r in bound)
    result=prepare(source)
    text='\n'.join(v.decode() for k,v in result['files'].items() if k.endswith('.cs'))
    assert 'public dynamic Total;' in text and ').Total = ' in text and '__sourceReceiver' in text
    assert 'return (this).Total;' in text


def test_iterator_result_reassignment_and_shadowed_catch_are_supported(tmp_path):
    source=tmp_path/'iterate.js'
    source.write_text('''function start(ctx,args,cb){function step(x){try{return cb.next(x);}catch(ctx){throw ctx;}} return step((cb=cb.apply(ctx,args)).next());}
function Host(){} Host.prototype.run=function(){return start(this,[],function(){this.value=2;return this.value;});};''')
    rows=list(draft_records(source))
    assert len(rows[0]['draftReceiverContracts'])==1
    assert {r['name'] for r in rows[0]['draftFields']}=={'value'}


def test_escaping_rebound_or_ambiguous_receiver_does_not_create_fields(tmp_path):
    source=tmp_path/'unsafe.js'
    source.write_text('''function escaping(ctx,cb){publish(cb);return cb.call(ctx);}
function changes(ctx,cb,other){ctx=other;return cb.call(ctx);}
function mixed(ctx,cb,other){cb.call(other);return cb.call(ctx);}
function rebound(ctx,cb,other){cb=other;return cb.call(ctx);}
function Host(){} Host.prototype.run=function(){
escaping(this,function(){this.a=1;});changes(this,function(){this.b=1;});
mixed(this,function(){this.c=1;});rebound(this,function(){this.d=1;});return 1;};''')
    rows=list(draft_records(source))
    assert not rows[0]['draftReceiverContracts'] and not rows[0]['draftFields']


def test_unknown_call_receiver_and_method_parameter_shadowing_are_not_inferred(tmp_path):
    source=tmp_path/'shadow.js'
    source.write_text('''function invoke(ctx,cb){return cb.call(ctx);}
function Host(){}
Host.prototype.other=function(other){return invoke(other,function(){this.a=1;});};
Host.prototype.shadow=function(invoke){return invoke(this,function(){this.b=1;});};
Host.prototype.ordinary=function(){return function(){return invoke(this,function(){this.c=1;});};};''')
    rows=list(draft_records(source))
    assert len(rows[0]['draftReceiverContracts'])==1
    assert not rows[0]['draftFields']


def test_direct_literal_call_and_pure_function_binding_targets(tmp_path):
    source=tmp_path/'direct.js'
    source.write_text('''function add(a,b){return a+b;}
function caller(){return add(3,4);}
function captures(){return external;}
function hasThis(){return this.x;}
function Host(){} Host.prototype.run=function(x){return (function(v){this.value=add(v,1);return this.value;}).call(this,x);};''')
    result=prepare(source)
    text='\n'.join(v.decode() for k,v in result['files'].items() if k.endswith('.cs'))
    assert 'public static dynamic Add(' in text
    assert '.Add(new object[] {3, 4})' in text
    assert 'public dynamic HasThis(' in text
    assert ').Value = ' in text and '.InvokeArray((object)(this)' in text


def test_captured_mutated_and_shadowed_function_calls_stay_unmapped(tmp_path):
    source=tmp_path/'bindings.js'
    source.write_text('''var outer=2;
function captures(x){return outer+x;}
function rebound(x){return x;}
rebound=unknown;
function root(){return captures(1)+rebound(2);}
function plain(x){return x+1;}
function shadow(plain){return plain(2);}
function keep(){return function nested(x){return x;};}''')
    result=prepare(source)
    text='\n'.join(v.decode() for k,v in result['files'].items() if k.endswith('.cs'))
    assert '.Captures(1)' not in text and '.Rebound(2)' not in text and '.Plain(2)' not in text


def test_arguments_or_eval_cannot_hide_an_escaping_callback(tmp_path):
    source=tmp_path/'indirect.js'
    source.write_text('''function indirect(ctx,cb){publish(arguments[1]);return cb.call(ctx);}
function evaluated(ctx,cb){eval("publish(cb)");return cb.call(ctx);}
function Host(){} Host.prototype.run=function(){return indirect(this,function(){this.hidden=1;});};''')
    assert not list(draft_records(source))[0]['draftReceiverContracts']


def test_source_literal_defaults_require_a_pure_prologue_and_trailing_parameters(tmp_path):
    from grea.recovery.code.js.code_draft_parameters import literal_defaults
    source=tmp_path/'defaults.js'
    source.write_text('''function yes(a,b,c){void 0===b&&(b=3),void 0===c&&(c=!1);return a;}
function effect(a,b){touch();void 0===b&&(b=3);return a;}
function reference(a,b){void 0===b&&(b=make());return a;}
function length(a,b){void 0===b&&(b=3);return arguments.length;}
function loose(a,b){null==b&&(b=3);return a;}
function middle(a,b,c){void 0===b&&(b=3);return a;}
function parameter(a,undefined,b){undefined===b&&(b=3);return a;}
''')
    rows=[r for r in draft_records(source) if r.get('record')=='function']
    defaults={r['method']['name']:literal_defaults(r['ast']) for r in rows}
    assert sorted(defaults.pop('yes').values())==['3','false']
    assert all(not d for d in defaults.values())
