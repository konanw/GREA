from grea.recovery.code.js.code_draft_completion import normal_completion, has_body_omission
from grea.recovery.code.js.code_draft_render import render_method
from recovery.code.js.test_code_draft_render import n, ident


def block(*body):
    return n('BlockStatement', body=list(body))


def test_completion_distinguishes_returns_throws_and_partial_branches():
    ret = n('ReturnStatement', argument=n('Literal', value=1))
    throw = n('ThrowStatement', argument=n('Literal', value='failure'))
    effect = n('ExpressionStatement', expression=n('CallExpression', callee=ident('work'), arguments=[]))
    assert normal_completion(block(effect))
    assert normal_completion(block(n('IfStatement', test=ident('flag'), consequent=ret)))
    assert not normal_completion(block(n('IfStatement', test=ident('flag'), consequent=ret, alternate=throw)))
    assert not normal_completion(block(throw, effect))
    assert normal_completion(block(n('FunctionDeclaration', body=block(ret)), effect))


def test_completion_finally_override_and_unknown_control_flow_blocked():
    ret = n('ReturnStatement', argument=n('Literal', value=1))
    effect = n('ExpressionStatement', expression=n('Literal', value=1))
    assert not normal_completion(block(n('TryStatement', block=block(effect), finalizer=block(ret))))
    assert normal_completion(block(n('TryStatement', block=block(ret), handler=n('CatchClause', body=block(effect)))))
    for kind in ('WhileStatement', 'SwitchStatement', 'LabeledStatement', 'UnsupportedDraftFragment'):
        assert not normal_completion(block(n(kind)))


def test_renderer_never_adds_normal_exit_after_omitted_or_unknown_source():
    for stmt in (n('WithStatement', object=ident('box'), body=block()),
                 n('WhileStatement', test=n('Literal', value=True), body=block()),
                 n('ExpressionStatement', expression=n('UnknownExpression'))):
        result=render_method({'name':'run'}, n('FunctionExpression',params=[],body=block(stmt)), b'')
        assert 'source_normal_completion_undefined' not in {d['code']for d in result['diagnostics']}
    for code in ('unsupported_expression','statement_renderer_recovery','destructuring_local_omitted','method_body_missing'):
        assert has_body_omission([{'code':code}])
