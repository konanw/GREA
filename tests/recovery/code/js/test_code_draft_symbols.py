import tempfile
import unittest
from pathlib import Path
from grea.recovery.code.js.code_graph import draft_records
from grea.recovery.code.js.code_draft_symbols import DraftSymbols
from grea.recovery.code.js.code_drafts import _class_records, _identifier

SOURCE='''var Rules=(function(){function C(){}
C.cookware2Recipe=null;
C.foo=function(x){return x;};
C.Foo=function(x){return x+1;};
C._findRecipesWith=function(x){return C.cookware2Recipe;};
C.find=function(x){return this._findRecipesWith(x)+C.foo(x)+C.Foo(x);};
C.shadow=function(C){return C.foo(1);};
C.arrow=function(){return ()=>this.foo(1);};
C.normal=function(){return function(){return this.foo(1);};};
C.closure=function(v){var e=v;return [1].map(function(x){return e+x;});};
return C;})(); throw new Error("must never execute source");'''


def nodes(ast):
    stack=[ast]
    while stack:
        n=stack.pop()
        if isinstance(n,dict):
            yield n
            stack.extend(v for k,v in n.items()if not k.startswith('_draft')and isinstance(v,(dict,list)))
        elif isinstance(n,list):stack.extend(n)


class DraftSymbolTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'own.js';self.path.write_text(SOURCE)
        self.rows=list(draft_records(self.path));self.header=self.rows[0]
        _,_,names=_class_records(self.header);self.planner=DraftSymbols(self.header,names,_identifier)
        self.methods={r['method']['name']:r for r in self.rows if r.get('record')=='function' and r['kind']=='indexed_method'}

    def test_declarations_calls_fields_and_case_collision_share_exact_symbol_mapping(self):
        foo=self.planner.target_name(self.methods['foo']['method']);upper=self.planner.target_name(self.methods['Foo']['method'])
        self.assertNotEqual(foo,upper)
        row=self.methods['find'];self.planner.annotate(row['ast'],row['method'])
        mapped=[n['_draftMember']for n in nodes(row['ast'])if '_draftMember'in n]
        self.assertEqual({n['name']for n in mapped},{foo,upper,self.planner.target_name(self.methods['_findRecipesWith']['method'])})
        self.assertTrue(all(n['receiver']=='static_owner'for n in mapped))
        row=self.methods['_findRecipesWith'];self.planner.annotate(row['ast'],row['method'])
        field=next(n['_draftMember']for n in nodes(row['ast'])if '_draftMember'in n)
        self.assertEqual(field['name'],'Cookware2Recipe')

    def test_parameter_shadowing_and_normal_function_this_are_not_rewritten(self):
        row=self.methods['shadow'];self.planner.annotate(row['ast'],row['method'])
        member=next(n for n in nodes(row['ast'])if n.get('type')=='MemberExpression')
        self.assertNotIn('_draftMember',member);self.assertEqual(member['_draftUnresolvedMember']['reason'],'unknown_receiver_type')
        self.assertNotIn('_draftIdentifierTarget',member['object'])
        normal=self.methods['normal'];self.planner.annotate(normal['ast'],normal['method'])
        inner=next(n for n in nodes(normal['ast'])if n.get('type')=='ThisExpression')
        self.assertNotIn('thisOwnerBindingId',inner)
        arrow=self.methods['arrow'];self.planner.annotate(arrow['ast'],arrow['method'])
        member=next(n for n in nodes(arrow['ast'])if n.get('type')=='MemberExpression')
        self.assertIn('_draftMember',member)

    def test_nested_capture_identity_and_function_parent_survive(self):
        outer=self.methods['closure']['method'];inner=next(r for r in self.rows if r.get('record')=='function' and r['kind']=='auxiliary_function'and r['method'].get('parentFunctionId')==outer['id'])
        captures=self.planner.capture_parameters(inner['method']);capture=next(c for c in captures if c['sourceName']=='e')
        self.assertTrue(capture['targetName'].startswith('__capture_e_'))
        self.planner.annotate(inner['ast'],inner['method'],captures)
        refs=[n for n in nodes(inner['ast'])if n.get('type')=='Identifier'and n.get('bindingId')==capture['bindingId']]
        self.assertTrue(refs);self.assertTrue(all(n.get('_draftIdentifierTarget')==capture['targetName']for n in refs))
        self.assertEqual(inner['ast']['draftFunctionId'],inner['method']['id'])

    def test_captured_constructor_is_a_value_not_a_csharp_type(self):
        ast=dict(type='NewExpression',callee=dict(type='Identifier',name='Ctor',bindingId='captured:ctor'),arguments=[])
        self.planner.annotate(ast,{},[dict(bindingId='captured:ctor',targetName='__capture_ctor')])
        self.assertTrue(ast['_draftValueConstruction'])
        self.assertEqual(ast['callee']['_draftIdentifierTarget'],'__capture_ctor')

    def test_mutated_constructor_binding_retains_uncertainty(self):
        bid=self.methods['foo']['method']['ownerBindingId'];header=dict(self.header,draftMutatedBindings=[bid])
        _,_,names=_class_records(header);planner=DraftSymbols(header,names,_identifier)
        row=self.methods['find'];planner.annotate(row['ast'],row['method'])
        members=[n for n in nodes(row['ast'])if n.get('type')=='MemberExpression']
        self.assertTrue(members);self.assertTrue(all('_draftMember'not in n for n in members))
        self.assertTrue(all(n['_draftUnresolvedMember']['reason']=='mutated_owner_binding'for n in members))

    def test_global_adapters_remain_available_but_shadowed_receivers_are_uncertain(self):
        for receiver in ('Math', 'cc'):
            prop='abs' if receiver=='Math' else 'v2'
            obj=dict(type='Identifier',name=receiver,bindingId=None)
            member=dict(type='MemberExpression',object=obj,property=dict(type='Identifier',name=prop),computed=False)
            self.planner.annotate(member,{})
            self.assertNotIn('_draftUnresolvedMember',member)
            obj['bindingId']='parameter:shadow'
            self.planner.annotate(member,{})
            self.assertEqual(member['_draftUnresolvedMember']['reason'],'unknown_receiver_type')

    def test_known_static_owner_keeps_unknown_member_name_and_diagnostic(self):
        bid=self.methods['foo']['method']['ownerBindingId']
        obj=dict(type='ThisExpression',thisOwnerBindingId=bid,thisStatic=True)
        member=dict(type='MemberExpression',object=obj,property=dict(type='Identifier',name='unknownGetter'),computed=False)
        self.planner.annotate(member,{})
        self.assertNotIn('_draftMember',member)
        self.assertEqual(member['_draftUnresolvedMember']['sourceName'],'unknownGetter')
        self.assertTrue(obj['_draftStaticThisOwner'])


def test_known_type_member_has_type_receiver_without_value_parentheses(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    source=tmp_path/'input.js'
    source.write_text('var A=(function(){function C(){} C.read=function(){return C.external;};return C;})();')
    result=prepare(source)
    text='\n'.join(v.decode() for k,v in result['files'].items() if k.endswith('.cs'))
    assert 'return A.external;' in text
    assert '(A).external' not in text
    # Unknown member remains a compiler error, not a fabricated storage slot.
    assert 'dynamic External' not in text


def test_unknown_this_alias_member_keeps_the_instance_receiver(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    source=tmp_path/'input.js'
    source.write_text('function C(){} C.prototype.read=function(){var self=this;return self.external;};')
    result=prepare(source)
    text='\n'.join(v.decode() for k,v in result['files'].items() if k.endswith('.cs'))
    assert 'return (self).external;' in text


def test_instance_members_survive_external_constructor_reassignment(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    source=tmp_path/'mutated.js'
    source.write_text('''var Rules=(function(){function C(){this.value=3;return this.value;}
C.prototype.read=function(){var self=this;return this.value+self.value;};
C.prototype.external=function(){return C.value;};
C.staticRead=function(){return this.value;};C=decorate(C);return C;})();''')
    prepared=prepare(source)
    text='\n'.join(v.decode() for k,v in prepared['files'].items() if k.endswith('.cs'))
    assert 'public dynamic Value;' in text
    assert '(this).Value = 3;' in text and '.Add((object)((this).Value), (object)((self).Value))' in text
    assert 'return (C).value;' in text
    assert 'return (this).value;' in text  # static this is still uncertain
    assert prepared['report']['draftSymbols']['counts']['mappedInstanceMembersOfMutatedOwner']>=4


def test_class_alias_chains_share_source_owner_and_dependency(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    import json
    source=tmp_path/'aliases.js'
    source.write_text('''var Rules=(function(){function C(){}C.value=2;
C.read=function(){return C.value;};return C;})();var Alias=Rules;var Other=Alias;
function use(){Other.value+=1;return Alias.read();}''')
    result=prepare(source)
    aliases=result['report']['draftSymbols']['classAliases']
    assert len(aliases)==2 and len({a['classId'] for a in aliases})==1
    row=next(r for r in result['report']['functions'] if r['sourceName']=='use')
    text=result['files'][row['targetPath']].decode()
    assert 'Rules.Value' in text and 'Rules.Read(' in text
    assert 'Other.' not in text and 'Alias.' not in text
    plan=json.loads(result['files'][result['report']['moduleRecoveryPlan']['path']])
    caller=next(r for r in plan['functions'] if r['id']==row['methodId'])
    factory=next(r for r in plan['functions'] if r['role']=='class_factory')
    assert factory['id'] in caller['functionDependencies']
    assert all(a['initializationStatus']=='source_assignment_not_adopted' for a in plan['bindingAliases'])


def test_mutated_forward_and_shadowed_class_aliases_stay_unresolved(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    source=tmp_path/'aliases.js'
    source.write_text('''var Before=Rules;var Rules=(function(){function C(){}C.read=function(){return 2;};return C;})();
var Changed=Rules;Changed=other;var Stable=Rules;
function shadow(Stable){return Stable.read();}
function use(){return Before.read()+Changed.read()+Stable.read();}''')
    result=prepare(source)
    aliases=result['report']['draftSymbols']['classAliases']
    assert len(aliases)==1
    use=next(r for r in result['report']['functions'] if r['sourceName']=='use')
    text=result['files'][use['targetPath']].decode()
    # Unresolved script-level aliases stay run-time lookups on the source global object.
    assert '.Global.Before).read()' in text and '.Global.Changed).read()' in text and 'Rules.Read(' in text
    shadow=next(r for r in result['report']['functions'] if r['sourceName']=='shadow')
    text=result['files'][shadow['targetPath']].decode()
    assert '(Stable).read()' in text and 'Rules.Read(' not in text


def test_class_alias_mutated_origin_does_not_become_a_type(tmp_path):
    from grea.recovery.code.js.code_drafts import prepare
    source=tmp_path/'aliases.js'
    source.write_text('''var Rules=(function(){function C(){}C.read=function(){return 2;};return C;})();
var Alias=Rules;Rules=other;function use(){return Alias.read();}''')
    result=prepare(source)
    assert result['report']['draftSymbols']['classAliases']==[]


def test_mutated_owner_does_not_choose_an_ambiguous_instance_method(tmp_path):
    source=tmp_path/'duplicate.js'
    source.write_text('''function C(){} C.prototype.read=function(){return 1;};
C.prototype.read=function(){return 2;}; C.prototype.run=function(){return this.read();};C=other;''')
    rows=list(draft_records(source));_,_,names=_class_records(rows[0]);planner=DraftSymbols(rows[0],names,_identifier)
    row=next(r for r in rows if r.get('record')=='function' and r['method']['name']=='run')
    planner.annotate(row['ast'],row['method'])
    member=next(n for n in nodes(row['ast']) if n.get('type')=='MemberExpression')
    assert '_draftMember' not in member
