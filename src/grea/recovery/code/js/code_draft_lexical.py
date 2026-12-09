"""Plan source constructor values inside a retained lexical body.

The enclosing initializer is kept in source order; this never promotes a
captured value to a process-wide field or removes a class factory call.
"""


def plan(ast, declarations, classes, class_aliases=None):
    nodes = []
    todo = [ast]
    while todo:
        node = todo.pop()
        if not isinstance(node, dict):
            continue
        nodes.append(node)
        for key, value in node.items():
            if key.startswith('_draft'):
                continue
            if isinstance(value, dict):
                todo.append(value)
            elif isinstance(value, list):
                todo.extend(n for n in value if isinstance(n, dict))
    assigned = {id(node['init']): node.get('id', {}).get('bindingId') for node in nodes
                if node.get('type') == 'VariableDeclarator' and isinstance(node.get('init'), dict)}
    constructors = {}
    constructor_bindings = set()
    for node in nodes:
        if node.get('draftConstructorFunction'):
            constructor_bindings.update(bid for bid in ((node.get('id') or {}).get('bindingId'), assigned.get(id(node))) if bid)
        if (node is ast or not node.get('draftConstructorFunction')
                or node.get('type') not in ('FunctionDeclaration', 'FunctionExpression')
                or node.get('async') or node.get('generator')
                or any(p.get('type') != 'Identifier' for p in node.get('params', []))):
            continue
        for binding in ((node.get('id') or {}).get('bindingId'), assigned.get(id(node))):
            if binding:
                constructors[binding] = node
    local_bindings = {(node.get('id') or {}).get('bindingId') for node in nodes
                      if node.get('type') in ('VariableDeclarator','FunctionDeclaration') and node is not ast}
    aliases = {row['bindingId'] for row in classes.values()
               if row.get('constructorBindingId') in constructors and row.get('bindingId') in local_bindings}
    constructor_owners = set(constructors) | aliases
    # Aliases declared inside the retained body remain ordinary source values;
    # their initializer is not replaced by a CLR type or dropped.
    local_aliases=set(class_aliases or {}) & local_bindings
    parameters = {parameter.get('bindingId') for node in nodes
                  if node.get('type') in ('FunctionDeclaration','FunctionExpression','ArrowFunctionExpression')
                  for parameter in node.get('params', []) if parameter.get('type') == 'Identifier'}
    known_owners = {row.get('ownerBindingId') for row in declarations.values()} - {None}
    # A parameter/local receiving a source property assignment is a value, not
    # a static CLR type. Keep the assignment and its receiver in the same body.
    owners = constructor_owners | local_aliases | (known_owners & (parameters | local_bindings) - constructor_bindings)
    constructor_nodes = {id(node) for node in constructors.values()}
    members = set()
    for node in nodes:
        if (node.get('type') == 'NewExpression' and node.get('callee', {}).get('bindingId') in local_bindings
                and node.get('callee', {}).get('bindingId') is not None):
            node['_draftValueConstruction'] = True
        if (node.get('type') == 'BinaryExpression' and node.get('operator') == 'instanceof'
                and node.get('right', {}).get('bindingId') in (owners | local_bindings | parameters) - {None}):
            node['_draftValueInstanceOf'] = True
        row = declarations.get(node.get('draftFunctionId'), {})
        if row.get('ownerBindingId') in owners:
            node['_draftLexicalMember'] = True
            node['_draftLexicalMemberKind'] = ('lexical_constructor_member' if row['ownerBindingId'] in constructor_owners
                                                else 'lexical_value_member')
            members.add(row['id'])
        elif (node is not ast and row.get('kind') == 'indexed_method' and row.get('ownerBindingId') is None
              and row.get('ownerAlias') and not node.get('async') and not node.get('generator')
              and all(p.get('type') == 'Identifier' for p in node.get('params', []))):
            # A write to an unresolved global receiver still owns its function
            # definition. Retain that write/capture once; do not invent another
            # CLR static method. The global receiver dependency remains open.
            node['_draftLexicalMember'] = True
            node['_draftLexicalMemberKind'] = 'unresolved_global_receiver_member'
            members.add(row['id'])
        if id(node) in constructor_nodes:
            node['_draftLexicalConstructor'] = True
    return owners, members
