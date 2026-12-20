"""Config development command declarations and orchestration.

Algorithms and transaction guards remain in grea.development.
"""

from grea.contracts.command import StageActions

actions = StageActions("development")


@actions.declare("config", route="")
def _config_parameters(sub):
    config = sub.add_parser("config").add_subparsers(dest="action", required=True)
    validate = config.add_parser("validate")
    validate.add_argument("--schema", required=True)
    validate.add_argument("--input", required=True)
    generate = config.add_parser("generate")
    generate.add_argument("--schema", required=True)
    generate.add_argument("--out", required=True)


@actions.handle("config")
def _config(a):
    from grea.development.configuration import validate, generate

    return validate(a.schema, a.input) if a.action == "validate" else generate(a.schema, a.out)


@actions.declare("config3", route="schema")
def _config3_parameters(sub):
    config3 = sub.add_parser("config3").add_subparsers(dest="action", required=True)
    cv = config3.add_parser("validate")
    cv.add_argument("--schema", required=True)
    cv.add_argument("--input", required=True)
    cv.add_argument("--tables")
    cv.add_argument("--project")
    cg = config3.add_parser("generate")
    cg.add_argument("--schema", required=True)
    cg.add_argument("--out", required=True)
    cg.add_argument("--json", choices=("newtonsoft", "framework"), default="newtonsoft",
                    help="JSON reader of the C# code: newtonsoft also writes Go code and checks every rule at run time; framework writes C# only, "
                         "for com.grea.framework, without Newtonsoft and usable in battle rules outside Unity")
    cc = config3.add_parser("compare")
    cc.add_argument("--before-schema", required=True)
    cc.add_argument("--after-schema", required=True)
    cc.add_argument("--before-input")
    cc.add_argument("--after-input")


@actions.handle("config3")
def _config3(a):
    from grea.development.configuration_v3 import validate, generate, compare
    from grea.kernel.io import load, read

    if a.action == "validate":
        return validate(a.schema, a.input, load(read(a.tables)) if a.tables else None, a.project)
    if a.action == "generate":
        return generate(a.schema, a.out, a.json)
    return compare(a.before_schema, a.after_schema, a.before_input, a.after_input)


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


