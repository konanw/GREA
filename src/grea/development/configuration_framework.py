"""C# records for a configuration schema that are read with the Json reader of com.grea.framework.

They need neither Newtonsoft Json nor Unity, so battle rules that run outside the engine can use them. The reader checks
names, types, enums and integer widths; ranges and references are checked before by `config schema-validate`.
"""

import json

from grea.kernel.errors import fail

from grea.development.configuration_v3 import _definition_type_name, _namespace, _resolve_defs, _safe_name

READER = '''    static class READER
    {
        public static JsonObject Object(object value, string path, params string[] names)
        {
            var item = value as JsonObject ?? throw Error(path, "expected an object");
            foreach (var key in item.Keys) if (Array.IndexOf(names, key) < 0) throw Error(path + "/" + key, "unknown property");
            return item;
        }

        public static object Need(JsonObject item, string name, string path) => item.TryGet(name, out var value) ? value : throw Error(path + "/" + name, "required property missing");
        public static string Text(object value, string path) => value as string ?? throw Error(path, "expected text");
        public static bool Flag(object value, string path) => value is bool flag ? flag : throw Error(path, "expected true or false");
        public static double Number(object value, string path) => value is double number ? number : throw Error(path, "expected a number");

        public static long Whole(object value, string path, double least, double most)
        {
            double number = Number(value, path);
            return number == Math.Floor(number) && number >= least && number <= most ? (long)number : throw Error(path, "expected a whole number in range");
        }

        public static int Int(object value, string path) => (int)Whole(value, path, int.MinValue, int.MaxValue);
        public static long Long(object value, string path) => Whole(value, path, -9007199254740991, 9007199254740991);

        public static List<T> List<T>(object value, string path, Func<object, string, T> read)
        {
            var items = value as List<object> ?? throw Error(path, "expected an array");
            var result = new List<T>(items.Count);
            for (int i = 0; i < items.Count; i++) result.Add(read(items[i], path + "/" + i));
            return result;
        }

        public static Dictionary<string, T> Map<T>(object value, string path, Func<object, string, T> read)
        {
            var items = value as JsonObject ?? throw Error(path, "expected an object");
            var result = new Dictionary<string, T>(StringComparer.Ordinal);
            foreach (var key in items.Keys) result[key] = read(items[key], path + "/" + key);
            return result;
        }

        public static FormatException Error(string path, string message) => new FormatException("Configuration " + path + ": " + message);
    }
'''


def generate_framework_source(schema):
    classes, enums = {}, {}

    def visit(raw, hint):
        """(C# type, reader as a method group or lambda, whether it is a value type)."""
        if "$ref" in raw:
            hint = _definition_type_name(raw["$ref"], {key: value for key, value in raw.items() if key != "$ref"})
        node = _resolve_defs(schema, raw)
        kind, name = node["type"], _safe_name(node.get("name") or hint)
        if kind == "enum":
            if name not in enums:
                members = {}
                for value in node["values"]:
                    base = member = _safe_name(str(value)) if node["base"] == "string" else "Value_" + str(value).replace("-", "Neg")
                    number = 2
                    while member in members:
                        member, number = f"{base}_{number}", number + 1
                    members[member] = value
                enums[name] = node, members
            return name, name + "Reader.Read", True
        if kind == "object":
            if name not in classes:
                classes[name] = None
                fields, used = [], set()
                for key, child_raw in node.get("properties", {}).items():
                    prop = _safe_name(key)
                    prop = base = prop[:1].upper() + prop[1:]
                    number = 2
                    while prop in used or prop in (name, "Read"):
                        prop, number = f"{base}_{number}", number + 1
                    used.add(prop)
                    fields.append((key, prop, *visit(child_raw, f"{name}_{_safe_name(key)}"), _resolve_defs(schema, child_raw), key in node.get("required", [])))
                classes[name] = fields, bool(node.get("additionalProperties", False))
            return name, name + ".Read", False
        if kind in ("array", "dictionary"):
            inner, read, _ = visit(node["items" if kind == "array" else "values"], hint + ("Item" if kind == "array" else "Value"))
            shape, method = (f"List<{inner}>", "List") if kind == "array" else (f"Dictionary<string, {inner}>", "Map")
            return shape, f"(v, p) => ConfigurationReader.{method}(v, p, {read})", False
        if kind == "integer" and node.get("bits", 32) == 128:
            fail("CONFIG_SCHEMA_FRAMEWORK", hint, "128-bit integers need the Newtonsoft output")
        types = dict(string=("string", "Text", False), boolean=("bool", "Flag", True), decimal=("double", "Number", True),
                     integer=("int", "Int", True) if node.get("bits", 32) == 32 else ("long", "Long", True))
        return types[kind][0], "ConfigurationReader." + types[kind][1], types[kind][2]

    root, _, _ = visit(schema["root"], schema.get("rootName", "ConfigurationRoot"))
    if root not in classes:
        fail("CONFIG_SCHEMA_FRAMEWORK", "root", "The root must be an object")
    lines = ["// <auto-generated by grea config schema-generate --json framework. Do not edit.>", "using System;", "using System.Collections.Generic;",
             "using Grea.Game.Contracts;", "", "namespace " + _namespace(schema.get("namespace", "GreaDevelopment.GeneratedConfig")), "{"]
    for name, (node, members) in enums.items():
        lines += [f"    public enum {name}{' : long' if node['base'] == 'integer' else ''}", "    {",
                  *(f"        {member}{f' = {value}' if node['base'] == 'integer' else ''}," for member, value in members.items()), "    }", "",
                  f"    static class {name}Reader", "    {", f"        public static {name} Read(object value, string path)", "        {"]
        if node["base"] == "string":
            lines += ["            switch (ConfigurationReader.Text(value, path))", "            {",
                      *(f"                case {json.dumps(value)}: return {name}.{member};" for member, value in members.items()),
                      '                default: throw ConfigurationReader.Error(path, "unknown value " + value);', "            }"]
        else:
            lines += [f"            var known = ({name})ConfigurationReader.Long(value, path);",
                      f'            return Enum.IsDefined(typeof({name}), known) ? known : throw ConfigurationReader.Error(path, "unknown value " + value);']
        lines += ["        }", "    }", ""]
    for name, (fields, extra) in classes.items():
        lines += [f"    public sealed class {name}", "    {"]
        body = []
        for key, prop, ctype, read, value_type, node, required in fields:
            default = node.get("default", {})
            empty = node.get("nullable", False) or not required and default.get("policy") == "preserve"
            shown = ctype + "?" if empty and value_type else ctype
            lines.append(f"        public {shown} {prop} {{ get; private set; }}")
            call = f"ConfigurationReader.{read.split('ConfigurationReader.', 1)[1].replace('(v, p, ', '({0}, {1}, ', 1)}" if read.startswith("(v, p)") else read + "({0}, {1})"
            place = f'path + "/" + {json.dumps(key)}'
            if required:
                source = f"ConfigurationReader.Need(item, {json.dumps(key)}, path)"
            elif default.get("policy") == "value":
                source = f"(item.TryGet({json.dumps(key)}, out var {'has' + prop}) ? {'has' + prop} : Json.Parse({json.dumps(json.dumps(default['value'], ensure_ascii=False, default=float))}))"
            else:
                source = f"item[{json.dumps(key)}]"
            # A missing and an explicitly empty optional value are both null here.
            body.append(f"            result.{prop} = " + (f"{source} is object {'some' + prop} ? {call.format('some' + prop, place)} : " + (f"({shown})null" if value_type else "null")
                                                           if empty else call.format(source, place)) + ";")
        names = "".join(", " + json.dumps(field[0]) for field in fields)
        lines += ["", f"        public static {name} Read(object value, string path)", "        {",
                  '            var item = value as JsonObject ?? throw ConfigurationReader.Error(path, "expected an object");' if extra else f"            var item = ConfigurationReader.Object(value, path{names});",
                  f"            var result = new {name}();", *body, "            return result;", "        }"]
        if name == root:
            lines += ["", f'        public static {name} Parse(string json) => Read(Json.Parse(json), "$");']
        lines += ["    }", ""]
    # Named after the root, so that several tables can share one namespace.
    return ("\n".join(lines) + "\n" + READER + "}\n").replace("ConfigurationReader.", root + "Reader.").replace("class READER", f"class {root}Reader")
