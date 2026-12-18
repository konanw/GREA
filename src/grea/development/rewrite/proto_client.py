"""Generate a Unity protocol client using the server schemas and recovered codec evidence."""
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from grea.common import package_root
from grea.development.recovered_codec_go import _bound, _go_names
from grea.development.recovered_codec_proto import NESTED, _fields, _schema
from grea.host.files import publish_directory
from grea.host.provider_tools import catalog, resolve
from grea.kernel.errors import fail

VERSION = "34.1"
ANY = "type.googleapis.com/"
TEMPLATES = Path(__file__).with_name("proto_client_templates")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)*")
FRAMEWORK = ("grea/client/v1/client.proto", "grea/server/v1/server.proto")


def _json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _write(path, value):
    path.write_bytes((json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode())


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f"Invalid qualified name: {value!r}")
    return value


def _literal(value):
    return json.dumps(value, ensure_ascii=True)


def _command(argv):
    run = subprocess.run(argv, capture_output=True, text=True, timeout=180)
    if run.returncode:
        raise ValueError(run.stderr.strip())
    return run.stdout


def _schemas(roots, patterns):
    sources = {}
    for pattern in (*FRAMEWORK, *patterns):
        path = Path(pattern)
        if path.is_absolute() or ".." in path.parts or path.suffix != ".proto":
            raise ValueError(f"Expected a relative .proto path or glob: {pattern}")
        matches = [(root, p) for root in roots for p in sorted(root.glob(pattern)) if p.is_file()]
        if not matches:
            raise ValueError(f"No proto inputs match {pattern}")
        for root, match in matches:
            name = match.relative_to(root).as_posix()
            if name in sources and sources[name] != match:
                raise ValueError(f"Ambiguous protobuf import: {name}")
            sources[name] = match
    return sources


def _protoc(executable):
    candidate = executable or shutil.which("protoc")
    if candidate and _command([candidate, "--version"]).strip() == f"libprotoc {VERSION}":
        return Path(shutil.which(candidate) or candidate).resolve()
    if executable:
        raise ValueError(f"--protoc must be libprotoc {VERSION}")
    return resolve("protoc")


def _descriptors(protoc, roots, sources, stage, generated):
    include = protoc.parent.parent / "include"
    roots = [*roots, include]
    descriptor = stage / "protocol.pb"
    argv = [str(protoc), *(f"-I{p}" for p in roots), "--include_imports",
            f"--descriptor_set_out={descriptor}"]
    _command([*argv, *sorted(sources)])
    # protoc itself decodes the descriptor set. This uses the same pinned compiler
    # and avoids an additional Python protobuf dependency.
    # Compile every project-owned dependency in the descriptor closure, including imports
    # outside the explicitly named game schemas. The runtime supplies the well-known types.
    # --decode writes text-mode stdout, which ends lines with CRLF on Windows.
    decoded = subprocess.run([str(protoc), f"-I{include}", "--decode=google.protobuf.FileDescriptorSet",
                              "google/protobuf/descriptor.proto"], input=descriptor.read_bytes(),
                             capture_output=True, check=True, timeout=180).stdout.decode().replace("\r\n", "\n")
    names = re.findall(r'^  name: "([^"]+)"$', decoded, re.M)
    files = {}
    for name in names:
        matches = [root / name for root in roots if (root / name).is_file()]
        if len(set(matches)) != 1:
            raise ValueError(f"Missing or ambiguous descriptor input: {name}")
        files[name] = matches[0]
    compile_names = [name for name in sorted(files) if not name.startswith("google/protobuf/")]
    _command([str(protoc), *(f"-I{p}" for p in roots),
              f"--csharp_out={generated}", "--csharp_opt=base_namespace=", *compile_names])
    reflections = []
    for cs in sorted(generated.rglob("*.cs")):
        text = cs.read_text(encoding="utf-8")
        cls = re.search(r"\bpublic static partial class (\w+Reflection)\b", text)
        ns = re.search(r"^namespace ([.\w]+) \{", text, re.M)
        if not cls:
            raise ValueError(f"Cannot locate C# generated descriptor: {cs.name}")
        reflections.append((ns[1] + "." if ns else "") + cls[1])
    # The top-level descriptors identify each message and its field names. Locate
    # message blocks at depth 1 by protoc's stable text indentation.
    messages = {}
    for file in decoded.split("\nfile {"):
        package = re.search(r'^  package: "([^"]+)"$', file, re.M)
        prefix = package[1] + "." if package else ""
        for block in re.findall(r"^  message_type \{\n(.*?)^  }", file, re.M | re.S):
            name = re.search(r'^    name: "([^"]+)"$', block, re.M)[1]
            fields = {}
            for field in re.findall(r"^    field \{\n(.*?)^    }", block, re.M | re.S):
                key = re.search(r'^      name: "([^"]+)"$', field, re.M)[1]
                fields[key] = (
                    int(re.search(r"^      number: (\d+)$", field, re.M)[1]),
                    re.search(r"^      type: TYPE_(\w+)$", field, re.M)[1],
                    re.search(r"^      label: LABEL_(\w+)$", field, re.M)[1] == "REPEATED",
                    (re.search(r'^      type_name: "\.([^"]+)"$', field, re.M) or [None, None])[1],
                    "      oneof_index:" in field,
                )
            messages[prefix + name] = fields
    return files, reflections, messages


def _type_url(value):
    if not isinstance(value, str) or not value.startswith(ANY):
        raise ValueError(f"Expected a canonical Any type URL: {value!r}")
    return _identifier(value[len(ANY):])


class Mappings:
    def __init__(self, codec, messages, settings):
        self.types = codec["types"]
        self.messages = messages
        self.aliases = settings.get("aliases", {})
        self.transforms = settings.get("transforms", {})
        self.partial_unions = set(settings.get("partial_unions", ()))
        self.plans = {}

    def require(self, url, legacy):
        pending = [(url, legacy)]
        added = {}
        while pending:
            key = pending.pop()
            if key in self.plans or key in added:
                continue
            added[key], nested = self._plan(*key)
            pending.extend(nested)
        self.plans.update(added)

    def _plan(self, url, legacy):
        full = _type_url(url)
        if full not in self.messages or legacy not in self.types:
            raise ValueError(f"No shared schema for {legacy} and {url}")
        proto = self.messages[full]
        old = self.types[legacy]
        if old["status"] not in ("proved", "single"):
            raise ValueError(f"{legacy}: recovered layout is {old['status']}")
        union = old["kind"] == "union"
        cases = old["cases"] if union else old["fields"]
        fields = _fields(legacy, cases, union, {c["field"]: i for i, c in enumerate(cases, 1)} if union else {})
        aliases = self.aliases.get(url)
        if aliases is not None:
            by_name = {f["name"]: f for f in fields}
            if set(aliases) != set(proto):
                raise ValueError(f"{url}: alias must name every target field")
            fields = [dict(by_name[name], proto=target, number=proto[target][0])
                      for target, name in sorted(aliases.items())]
        else:
            fields = [f for f in fields if not union or f["proto"] in proto]
        field_names = {f["proto"] for f in fields}
        if (field_names != set(proto) and not (union and url in self.partial_unions and field_names)):
            raise ValueError(f"{url}: recovered fields differ from the protobuf schema")
        rows, nested = [], []
        for f in fields:
            number, wire, repeated, nested_type, oneof = proto[f["proto"]]
            array = f.get("array")
            expected = {"u8": "UINT32", "u16": "UINT32", "u32": "UINT32", "u64": "UINT64",
                        "i8": "INT32", "i16": "INT32", "i32": "INT32", "i64": "INT64",
                        "f32": "FLOAT", "f64": "DOUBLE", "string": "STRING",
                        "struct": "MESSAGE", "union": "MESSAGE"}[f["wire"]]
            # Explicit aliases can intentionally convert signedness on a narrow
            # range (for example, an old signed int used for a nonnegative ID).
            wire_matches = expected == wire or (aliases is not None and
                expected in ("INT32", "UINT32", "INT64", "UINT64") and
                wire in ("INT32", "UINT32", "INT64", "UINT64"))
            if (number != f["number"] or not wire_matches or repeated != bool(array) or oneof != union):
                raise ValueError(f"{url}.{f['proto']}: field number, kind, or cardinality differs")
            if nested_type:
                nested.append((ANY + nested_type, f["type"]))
            transform = self.transforms.get(url, {}).get(f["proto"], {})
            rows.append(dict(number=number, name=f["name"], count=array.get("count") if array else None,
                             bound=_bound(f, legacy) if array else -1,
                             fixed=bool(array and "fixed" in array), string=f.get("maxBytes", 0),
                             when=f.get("when", []), select=f.get("select"), value=f.get("value"),
                             transform=transform, legacy=f.get("type") if nested_type else None))
        return (union, rows), nested


def _branches(doc, settings):
    """Compile explicit client-observable predicates against the cited variant indexes."""
    variants = {str(row["legacy_cmd"]): row for row in doc.get("overloads", [])}
    result = []
    for item in settings.get("branches", []):
        row = variants[str(item["cmd"])]
        variant = row["variants"][item["variant"]]
        predicates = item.get("where", {})
        response = item.get("where_reply", {})
        companions = item.get("requires_replies", [])
        for field, bounds in (*predicates.items(), *response.items()):
            _identifier(field)
            if (not isinstance(bounds, list) or len(bounds) not in (1, 2) or
                    any(type(v) is not int or not -(2**63) <= v < 2**63 for v in bounds) or
                    bounds[0] > bounds[-1]):
                raise ValueError(f"Invalid predicate for {field}: {bounds}")
        if any(type(cmd) is not int or not 0 < cmd < 65536 for cmd in companions):
            raise ValueError("Expected reply command IDs")
        result.append(dict(cmd=row["legacy_cmd"], request=item.get("request_cmd", row.get("request_cmd", row["legacy_cmd"])),
                           kind=variant.get("kind", item.get("kind")), where=predicates, whereReply=response,
                           requiresReplies=companions, when=item.get("notification"),
                           reply=item.get("reply", row["direction"] != "request"),
                           label=item["label"], condition=variant["condition"]))
    return result


def _emit_snapshot(path, reflections, requests, replies, plans, branches, settings):
    namespace = _identifier(settings["runtime_assembly"])
    lines = ["// <auto-generated />", "using Google.Protobuf.Reflection;",
             f"namespace {namespace}", "{", "    public static partial class LegacyProtocol", "    {"]
    lines += ["        public static readonly FileDescriptor[] Schemas = {"] + [
        f"            global::{name}.Descriptor," for name in reflections] + ["        };"]
    lines.append(f'        internal const string BundleType = {_literal(settings.get("bundle_type_url"))};')
    lines += ["        static RequestRoute Route(int cmd)", "        {", "            switch (cmd)", "            {"]
    for row in requests:
        cmd, member = row["cmd"], _literal(row["member"])
        if row["status"] == "stub":
            body = f"throw Unsupported({cmd}, {_literal(row['reason'])})"
        else:
            params = ", ".join(_literal(row.get(k)) for k in ("kind", "payload", "outcome", "view", "followup", "bindPlayer"))
            recovery = ", ".join(_literal(kind) for kind in row["recover"])
            body = f"return new RequestRoute({member}, {params}, new[] {{ {recovery} }})" if recovery else (
                f"return new RequestRoute({member}, {params}, System.Array.Empty<string>())")
        lines.append(f"                case {cmd}: {body};")
    lines += ['                default: throw Unsupported(cmd, "not in the semantic table");',
              "            }", "        }"]
    lines += ["        static ReplyRoute Reply(string typeUrl)", "        {", "            switch (typeUrl)", "            {"]
    for row in replies:
        lines.append(f"                case {_literal(row['url'])}: return new ReplyRoute({row['cmd']}, "
                     f"{_literal(row['member'])}, typeof(global::{_identifier(row['legacy'])}));")
    lines += ["                default: return null;", "            }", "        }"]
    lines += ["        static Shape Mapping(string typeUrl, System.Type legacyType)", "        {",
              "            switch (typeUrl)", "            {"]
    indexed = sorted(plans)
    urls = sorted({url for url, _ in indexed})
    for url in urls:
        lines.append(f"                case {_literal(url)}:")
        for index, (name, legacy) in enumerate(indexed):
            if name == url:
                lines.append(f"                    if (legacyType == typeof(global::{_identifier(legacy)})) return Shape{index}();")
        lines.append("                    break;")
    lines += ["            }", "            return null;", "        }"]
    for index, key in enumerate(indexed):
        union, fields = plans[key]
        lines += [f"        static Shape Shape{index}() => new Shape({_literal(union)}, new FieldMap[]", "        {"]
        for f in fields:
            guards = ", ".join(f"new Guard({_literal(x['field'])}, {x['equals']}L)" for x in f["when"])
            transform = f["transform"]
            factors = [float(transform.get(k, 1)) for k in ("to_proto", "to_legacy")]
            if any(not (-1e200 < v < 1e200) for v in factors):
                raise ValueError("Transform factors must be finite")
            args = [repr(f["number"]), _literal(f["name"]), _literal(f["count"]), repr(f["bound"]),
                    _literal(f["fixed"]), repr(f["string"]), _literal(f["select"]),
                    str(f["value"] or 0) + "L", f"new Guard[] {{ {guards} }}" if guards else "System.Array.Empty<Guard>()",
                    *(repr(v) + "d" for v in factors), str(int(transform.get("round_digits", -1))),
                    _literal(bool(transform.get("positive_only", False)))]
            # JSON null/boolean spellings are also C# literals.
            lines.append("            new FieldMap(" + ", ".join(args) + "),")
        lines += ["        });"]
    lines += ["        static string Classify(int cmd, RequestContext request, bool notification, bool reply,",
              "            Google.Protobuf.IMessage response = null, System.Collections.Generic.HashSet<int> bundle = null)", "        {"]
    for rule in branches:
        cond = [f"cmd == {rule['cmd']}", "reply" if rule["reply"] else "!reply",
                f"request.Cmd == {rule['request']}"] if rule["request"] else [f"cmd == {rule['cmd']}", "reply"]
        if rule["kind"]:
            cond.append(f"request.Kind == {_literal(rule['kind'])}")
        if rule["when"] is not None:
            cond.append("notification" if rule["when"] else "!notification")
        for subject, conditions in (("request.Payload", rule["where"]), ("response", rule["whereReply"])):
            for field, bounds in conditions.items():
                cond.append(f"Between({subject}, {_literal(field)}, {bounds[0]}L, {bounds[-1]}L)")
        for cmd in rule["requiresReplies"]:
            cond.append(f"bundle != null && bundle.Contains({cmd})")
        lines.append("            if (" + " && ".join(cond) + f") return {_literal(rule['label'])};")
    lines += ["            return null;", "        }"]
    lines += ["        static ViewRoute View(string typeUrl)", "        {", "            switch (typeUrl)", "            {"]
    for url, spec in sorted(settings.get("view_projections", {}).items()):
        lines.append(f"                case {_literal(url)}: return new ViewRoute(" +
                     ", ".join(_literal(spec[key]) for key in ("from", "to", "reply")) + ");")
    lines += ["                default: return null;", "            }", "        }"]
    default_reads = ", ".join(_literal(kind) for kind in settings.get("reconnect_reads", []))
    lines.append(f"        internal static readonly string[] ReconnectReads = new string[] {{ {default_reads} }};")
    lines.append("        static void InitializeHeader(object header)")
    lines.append("        {")
    for field, value in sorted(settings.get("header_constants", {}).items()):
        if type(value) is not int or not -(2**63) <= value < 2**63:
            raise ValueError(f"Header constant {field} must be a signed 64-bit integer")
        lines.append(f"            Set(header, {_literal(_identifier(field))}, {value}L);")
    lines.append("        }")
    contextual = sorted(set(settings.get("contextual_replies", [])))
    lines += ["        static bool RequiresReplyContext(int cmd) => " +
              (" || ".join(f"cmd == {int(cmd)}" for cmd in contextual) or "false") + ";", "    }", "}"]
    path.write_bytes(("\n".join(lines) + "\n").encode())


def _dispatch(doc, codec, messages, settings):
    if doc.get("schema_version") != 1 or codec.get("contract") != "grea-recovered-codec/1":
        raise ValueError("Expected protocol semantics schema_version 1 and grea-recovered-codec/1")
    body = _identifier(settings["legacy_body"])
    cases = {c["value"]: c for c in codec["types"][body]["cases"]}
    mappings = Mappings(codec, messages, settings)
    replies, reply_gaps, requests = [], [], []
    reply_urls = set()
    bridge = settings.get("bridge")
    bridge_payloads = settings.get("bridge_payloads", {})
    for key, reply in sorted(doc["legacy_replies_by_cmd"].items(), key=lambda item: int(item[0])):
        cmd = int(key)
        url = reply.get("type_url") or (bridge_payloads.get(cmd) if bridge else None)
        case = cases.get(cmd)
        try:
            if url is None or not case or "type" not in case or reply["name"] != case["field"] or url in reply_urls:
                raise ValueError("No unique typed reply matching the recovered packet member")
            mappings.require(url, case["type"])
        except (ValueError, KeyError) as exc:
            reply_gaps.append(dict(cmd=cmd, reason=str(exc)))
            continue
        reply_urls.add(url)
        replies.append(dict(cmd=cmd, member=case["field"], legacy=case["type"], url=url))
    mapped_replies = {row["cmd"] for row in replies}
    for request in sorted(doc["requests"], key=lambda row: row["cmd"]):
        cmd, member, status = request["cmd"], request["legacy_member"], request["status"]
        row = dict(cmd=cmd, member=member, inputStatus=status, status="stub")
        target = request.get("target") or {}
        try:
            case = cases.get(cmd)
            if not case or case["field"] != member or "type" not in case:
                raise ValueError("No matching recovered packet member")
            if status not in {"standard_execute", "typed_rejection_only", "standard_execute_with_account_flow"}:
                if not bridge:
                    raise ValueError(f"No equivalent standard Execute route ({status})")
                target = dict(route="ClientFrame.execute", expected_revision="absent",
                              kind=f"{bridge['kind_prefix']}{cmd}",
                              payload_type_url=target.get("adapter_payload_type_url") or bridge_payloads[cmd],
                              result_type_url=bridge["outcome_type_url"],
                              initial_view_type_url=settings["bundle_type_url"])
            if target.get("route") != "ClientFrame.execute" or target.get("expected_revision") != "absent":
                raise ValueError("Unsupported standard command or expected revision contract")
            for url in (target["payload_type_url"], target["result_type_url"], target["initial_view_type_url"]):
                if _type_url(url) not in messages:
                    raise ValueError(f"Missing server message {url}")
            missing = {reply["cmd"] for reply in request["legacy_replies"]} - mapped_replies
            if missing:
                raise ValueError(f"No conversion for response cmd(s): {', '.join(map(str, sorted(missing)))}")
            mappings.require(target["payload_type_url"], case["type"])
            followup = settings.get("followups", {}).get(str(cmd))
            if followup not in (None, "SignOut"):
                raise ValueError(f"Unsupported follow-up {followup}")
            row.update(status="generated", kind=target["kind"], payload=target["payload_type_url"],
                       view=target["initial_view_type_url"], outcome=target["result_type_url"], followup=followup,
                       bindPlayer=status == "standard_execute_with_account_flow",
                       recover=[spec["kind"] for spec in target.get("read_recovery", []) if not spec["query_type_url"]],
                       adapterOnlyNotifications=request.get("notification_delivery", {}).get("adapter_only_outputs", []),
                       unmappedNotifications=sorted(set(request["notify_cmds"]) - mapped_replies))
        except (ValueError, KeyError) as exc:
            row["reason"] = str(exc)
        requests.append(row)
    if len({row["cmd"] for row in requests}) != len(requests) or not requests:
        raise ValueError("Requests must contain distinct command IDs")
    if bridge and (failed := [row for row in requests if row["status"] == "stub"]):
        raise ValueError("Bridge cannot generate requests: " + "; ".join(
            f"{row['cmd']}: {row['reason']}" for row in failed))
    return requests, replies, reply_gaps, mappings.plans


def _bridge_schema(stage, sources, doc, codec, settings, codec_digest):
    """Add only schemas missing from the server's selected protobuf surface."""
    bridge = settings["bridge"]
    package = _identifier(bridge["package"])
    path = package.replace(".", "/") + "/bridge_payloads.proto"
    types = codec["types"]
    cases = {row["value"]: row for row in types[settings["legacy_body"]]["cases"]}
    names = _go_names(types)
    existing = {}
    for name, source in sources.items():
        text = source.read_text(encoding="utf-8")
        if not re.search(r"\bpackage\s+" + re.escape(package) + r"\s*;", text):
            continue
        existing.update((message, name) for message in re.findall(r"^\s*message\s+(\w+)\s*\{", text, re.M))
        for recovered, message in re.findall(r"// Recovered type ([\w.]+)\.\s*\nmessage (\w+)\s*\{", text):
            names[recovered] = message

    payloads = {}
    pending = []
    for row in doc["requests"]:
        cmd = row["cmd"]
        target = row.get("target") or {}
        if target.get("payload_type_url") or target.get("adapter_payload_type_url"):
            continue
        legacy = cases[cmd]["type"]
        payloads[cmd] = ANY + package + "." + names[legacy]
        pending.append(legacy)
    for cmd, row in doc["legacy_replies_by_cmd"].items():
        if row.get("type_url") or not cases.get(int(cmd), {}).get("type"):
            continue
        legacy = cases[int(cmd)]["type"]
        payloads[int(cmd)] = ANY + package + "." + names[legacy]
        pending.append(legacy)
    settings["bridge_payloads"] = payloads

    imports, missing = set(), {}
    while pending:
        legacy = pending.pop()
        name = names[legacy]
        if name in existing:
            imports.add(existing[name])
            continue
        if legacy in missing:
            continue
        entry = types[legacy]
        union = entry["kind"] == "union"
        fields = entry["cases"] if union else entry["fields"]
        numbers = {row["field"]: i for i, row in enumerate(fields, 1)} if union else {}
        missing[legacy] = _fields(legacy, fields, union, numbers)
        pending.extend(row["type"] for row in fields if row["wire"] in NESTED)
    if not missing:
        return {}
    output = stage / path
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(_schema(package, bridge["go_package"], names, sorted(missing), missing,
                              types, sorted(imports), codec_digest), encoding="utf-8", newline="\n")
    return {path: output}


def _stage(stage, protoc, roots, sources, semantics, codec, config):
    settings = _json(config)
    if settings.get("contract") != "grea-proto-client-config/1":
        raise ValueError("Expected grea-proto-client-config/1")
    generated_name, runtime_name, legacy_name, port_name = (
        _identifier(settings[key]) for key in ("generated_assembly", "runtime_assembly", "legacy_assembly", "port_assembly"))
    if len({generated_name, runtime_name, legacy_name, port_name}) != 4:
        raise ValueError("Generated, runtime, port and legacy assemblies must differ")
    legacy_packet = _identifier(settings["legacy_packet"])
    network_port = _identifier(settings["network_port"])
    generated, runtime, plugins = (stage / name for name in ("Generated", "Runtime", "Plugins"))
    for directory in generated, runtime, plugins:
        directory.mkdir()
    adapter_name = settings.get("adapter_assembly")
    adapter = runtime
    if adapter_name is not None:
        _identifier(adapter_name)
        if adapter_name in {generated_name, runtime_name, legacy_name, port_name}:
            raise ValueError("The adapter assembly must have its own name")
        adapter = stage / "Adapter"
        adapter.mkdir()
        (runtime / "AdapterAccess.cs").write_text(
            f'[assembly: System.Runtime.CompilerServices.InternalsVisibleTo("{adapter_name}")]\n', encoding="utf-8", newline="\n")
    doc = _json(semantics)
    evidence = _json(codec)
    if settings.get("bridge"):
        supplement = _bridge_schema(stage, sources, doc, evidence, settings, _sha(Path(codec)))
        roots = [*roots, stage]
        sources = {**sources, **supplement}
    files, reflections, messages = _descriptors(protoc, roots, sources, stage, generated)
    requests, replies, reply_gaps, plans = _dispatch(doc, evidence, messages, settings)
    branches = _branches(doc, settings)
    routes = {row["cmd"]: row for row in requests if row["status"] == "generated"}
    reply_index = {row["cmd"]: row["url"] for row in replies}
    for rule in branches:
        contexts = ((rule["where"], routes.get(rule["request"], {}).get("payload")),
                    (rule["whereReply"], reply_index.get(rule["cmd"])))
        for conditions, message_url in contexts:
            for path in conditions:
                name = _type_url(message_url)
                for part in path.split("."):
                    field = messages.get(name, {}).get(part)
                    if field is None or field[2]:
                        raise ValueError(f"Unknown scalar overload predicate {message_url}.{path}")
                    name = field[3]
                if field[1] not in {"INT32", "UINT32", "INT64", "UINT64"}:
                    raise ValueError(f"Expected an integer overload predicate {message_url}.{path}")
    reply_urls = {row["url"] for row in replies}
    for url, projection in settings.get("view_projections", {}).items():
        reply = projection["reply"]
        if (reply not in reply_urls or
                messages[_type_url(url)][projection["from"]][1:] != messages[_type_url(reply)][projection["to"]][1:]):
            raise ValueError(f"No compatible read projection for {url}")
    _emit_snapshot(adapter / "LegacyProtocol.Generated.cs", reflections, requests, replies, plans, branches, settings)
    for template in sorted(TEMPLATES.glob("*.cs")):
        text = (template.read_text(encoding="utf-8").replace("Grea.GeneratedProtocolRuntime", runtime_name)
                .replace("Grea.LegacyPacketContract", legacy_packet).replace("Grea.NetworkPortContract", network_port))
        directory = adapter if template.name in {"LegacyProtocol.cs", "StandardGameSession.cs"} else runtime
        (directory / template.name).write_bytes(text.encode())
    shared = package_root() / "tools" / "unity" / "server-client" / "com.grea.server-client" / "Runtime"
    for name in ("GreaClient.cs", "GreaSocket.cs", "WebSocketFrames.cs", "FrameConnections.cs", "TcpFrameCodec.cs"):
        text = (shared / name).read_text(encoding="utf-8").replace("namespace Grea.ServerClient", f"namespace {runtime_name}")
        (runtime / name).write_bytes(text.encode())
    for tool, name in (("google-protobuf-csharp", "Google.Protobuf.dll"),
                       ("system-runtime-compilerservices-unsafe", "System.Runtime.CompilerServices.Unsafe.dll")):
        shutil.copyfile(resolve(tool), plugins / name)
    legacy_references = [legacy_name, *map(_identifier, settings.get("legacy_dependencies", []))]
    assemblies = [(generated, generated_name, []), (runtime, runtime_name, [generated_name, port_name])]
    if adapter_name:
        assemblies.append((adapter, adapter_name, [runtime_name, generated_name, port_name, *legacy_references]))
    else:
        assemblies[1][2].extend(legacy_references)
    for directory, name, references in assemblies:
        _write(directory / (name + ".asmdef"), dict(name=name, rootNamespace=name, references=references,
                   autoReferenced=False, overrideReferences=True, noEngineReferences=True,
                   precompiledReferences=["Google.Protobuf.dll", "System.Runtime.CompilerServices.Unsafe.dll"]))
    linker = ElementTree.Element("linker")
    preserved = {legacy_packet, settings["legacy_body"], settings["legacy_header"]}
    preserved.update(legacy for _, legacy in plans)
    owners = {}
    type_assemblies = settings.get("legacy_type_assemblies", {})
    for name in sorted(preserved):
        assembly = _identifier(type_assemblies.get(name, legacy_name))
        if assembly not in legacy_references:
            raise ValueError(f"Unreferenced assembly {assembly} for legacy type {name}")
        if assembly not in owners:
            owners[assembly] = ElementTree.SubElement(linker, "assembly", fullname=assembly)
        ElementTree.SubElement(owners[assembly], "type", fullname=_identifier(name), preserve="all")
    ElementTree.indent(linker)
    (adapter / "link.xml").write_bytes(ElementTree.tostring(linker, encoding="utf-8") + b"\n")
    counts = Counter(row["status"] for row in requests)
    report = dict(contract="grea-rewrite-proto-client/1", protoc=VERSION, protobufRuntime=catalog()["google-protobuf-csharp"]["version"],
                  inputs=dict(semantics=_sha(Path(semantics)), codec=_sha(Path(codec)), config=_sha(Path(config)),
                              proto={name: _sha(path) for name, path in sorted(files.items())}),
                  requests=requests, replies=replies, replyGaps=reply_gaps, branches=branches,
                  partialUnions=sorted(settings.get("partial_unions", [])),
                  migrationGaps=doc.get("migration_gaps", []),
                  coverage=dict(total=len(requests), generated=counts["generated"], stubs=counts["stub"],
                                typedRejection=sum(row["status"] == "generated" and row["inputStatus"] == "typed_rejection_only"
                                                   for row in requests), replies=len(replies), replyGaps=len(reply_gaps)),
                  files={p.relative_to(stage).as_posix(): _sha(p) for p in sorted(stage.rglob("*")) if p.is_file()})
    _write(stage / "receipt.json", report)
    return report["coverage"]


def generate(semantics, codec, config, roots, patterns, output, *, executable=None):
    try:
        roots = list(dict.fromkeys(Path(path).resolve(strict=True) for path in roots))
        output = Path(output).absolute()
        if output.exists() or output.is_symlink():
            raise ValueError("--output must be a new directory")
        if any(output.resolve().is_relative_to(root) for root in roots):
            raise ValueError("--output must be outside the proto input roots")
        sources = _schemas(roots, patterns)
        protoc = _protoc(executable)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".grea-proto-client-", dir=output.parent) as temporary:
            stage = Path(temporary) / "output"
            stage.mkdir()
            coverage = _stage(stage, protoc, roots, sources, semantics, codec, config)
            publish_directory(stage, output)
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        fail("PROTO_CLIENT_GENERATION", output, str(error))
    return dict(output=str(output), receipt=str(output / "receipt.json"), coverage=coverage)
