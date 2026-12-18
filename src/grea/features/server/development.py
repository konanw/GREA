"""Server development command declarations and orchestration.

Algorithms and transaction guards remain in grea.development.
"""

from grea.contracts.command import StageActions

actions = StageActions("development")


@actions.declare("server", route="")
def _server_parameters(sub):
    server = sub.add_parser("server").add_subparsers(dest="action", required=True)
    server.add_parser("toolchain")
    si = server.add_parser("inspect")
    si.add_argument("--project", required=True)
    for name in ("generate", "module-generate", "compose-plan"):
        item = server.add_parser(name)
        item.add_argument("--spec", required=True)
        item.add_argument("--out", required=True)
    sm = server.add_parser("module-plan")
    sm.add_argument("--project", required=True)
    sm.add_argument("--spec", required=True)
    sm.add_argument("--out", required=True)
    sd = server.add_parser("protocol-diff")
    sd.add_argument("--before", required=True)
    sd.add_argument("--after", required=True)
    sg = server.add_parser("migration-plan")
    sg.add_argument("--project", required=True)
    sg.add_argument("--out", required=True)
    sb = server.add_parser("check")
    sb.add_argument("--project", required=True)
    sb.add_argument("--package", action="append")
    scb = server.add_parser("build")
    scb.add_argument("--project", required=True)
    scb.add_argument("--architecture", choices=("arm64", "amd64"), default="arm64")
    local = server.add_parser("build-local", help="Build one existing Go main package into a new host output directory.")
    local.add_argument("--project", required=True)
    local.add_argument("--package", required=True)
    local.add_argument("--out", required=True)
    lb = server.add_parser("local-bundle", help="Cross-compile the local-profile server for one platform and assemble its bundle beside it.")
    lb.add_argument("--project", required=True)
    lb.add_argument("--package", required=True)
    lb.add_argument("--bundle", required=True, help="Project directory holding the local profile's server.json and data")
    lb.add_argument("--target", required=True, help="<os>/<arch>: darwin/arm64, darwin/amd64, windows/amd64, windows/arm64, linux/amd64, linux/arm64")
    lb.add_argument("--out", required=True)
    st = server.add_parser("stack", help="Write a development deployment kit (image, Compose, configs, scripts) for single and distributed profiles.")
    st.add_argument("--project", required=True)
    st.add_argument("--package", required=True, help="Main package, ./cmd/<name>")
    st.add_argument("--out", help="New directory inside the project (default <project>/deploy)")
    st.add_argument("--game", help="Lowercase key naming databases, accounts and paths (default from the local config)")
    st.add_argument("--port-single", type=int, default=18080)
    st.add_argument("--port-distributed", type=int, default=18090)
    fixture = server.add_parser("verify-local-run", help="Verify a completed HTTP fixture trace against its manifest.")
    fixture.add_argument("--manifest", required=True)
    fixture.add_argument("--trace", required=True)
    fsync = server.add_parser("framework-sync", help="Require the GREA Go server framework version this GREA carries in a project's go.mod and go.sum, without network access; migrate a project that still uses a third_party copy.")
    fsync.add_argument("--project", required=True, help="Go module of the game server")
    fsync.add_argument("--version", help="Another framework version (vX.Y.Z) that is already in the Go module cache")
    fcheck = server.add_parser("framework-check", help="Report a project's framework version, its checksum, leftovers of older setups, and whether every Go module is available offline.")
    fcheck.add_argument("--project", required=True, help="Go module of the game server")
    srp = server.add_parser("rewrite-plan", help="Plan a Go server rewrite run from an architecture spec; run it with grea code rewrite-run.")
    srp.add_argument("--project", required=True)
    srp.add_argument("--spec", required=True)
    srp.add_argument("--output", required=True)
    srp.add_argument("--jobs", type=int)
    srp.add_argument("--agent")
    srp.add_argument("--model")
    srp.add_argument("--effort")
    srp.add_argument("--timeout-minutes", type=int)
    scb2 = server.add_parser("config-build", help="Build server/client configuration bundles from a protobuf schema and JSON tables.")
    scb2.add_argument("--schema", required=True)
    scb2.add_argument("--root", required=True)
    scb2.add_argument("--data", required=True)
    scb2.add_argument("--out", required=True)
    scb2.add_argument("--csharp-out")
    sce = server.add_parser("config-excel", help="Convert configuration JSON tables to or from one .xlsx workbook.")
    sce.add_argument("direction", choices=("export", "import"))
    sce.add_argument("--data", required=True)
    sce.add_argument("--workbook", required=True)
    suc = server.add_parser("unity-client", help="Install the GREA server client package and its locked runtime libraries into a Unity project.")
    suc.add_argument("--project", required=True)
    sce2 = server.add_parser("codec-extract", help="Describe the binary messages of recovered C# pack/unpack codec methods.")
    sce2.add_argument("--sources", required=True, action="append", help="Directory of recovered codec classes; repeatable")
    sce2.add_argument("--out", required=True, help="Description JSON to write")
    scg = server.add_parser("codec-go", help="Generate Go encoders and decoders for root types of a recovered codec description.")
    scg.add_argument("--description", required=True)
    scg.add_argument("--out", required=True, help="Go package directory")
    scg.add_argument("--package", required=True)
    scg.add_argument("--root", required=True, action="append", help="Qualified type to generate with its closure; repeatable")
    scg.add_argument("--member", action="append", default=[], help="<union>.<field> limiting a union to named members; repeatable")
    scg.add_argument("--prefix", default="codec")
    scp = server.add_parser("codec-proto", help="Generate typed protobuf schemas and Go mappings for recovered codec types.")
    scp.add_argument("--description", required=True)
    scp.add_argument("--out", required=True, help="Proto file directory")
    scp.add_argument("--mapping-out", required=True, help="Go mapping package directory")
    scp.add_argument("--package", required=True, help="Protobuf package")
    scp.add_argument("--go-package", required=True, help="Protoc Go import path")
    scp.add_argument("--codec-import", required=True, help="Import path of the codec-go package")
    scp.add_argument("--root", required=True, action="append", help="Qualified type; repeatable")
    scp.add_argument("--member", action="append", default=[], help="<union>.<field>; repeatable")
    scp.add_argument("--groups", help="JSON mapping qualified types to proto file stems")
    scp.add_argument("--import-prefix", default="", help="Path of --out relative to the protoc include root")
    scs = server.add_parser("codec-samples", help="Compile recovered codec classes unchanged and record the bytes their pack methods write for sample values.")
    scs.add_argument("--description", required=True)
    scs.add_argument("--sources", required=True, action="append", help="Directory the description's type sources are relative to; repeatable")
    scs.add_argument("--support", action="append", default=[], help="Runtime C# file or directory compiled alongside; repeatable")
    scs.add_argument("--spec", required=True, help="Sample spec JSON (grea-recovered-codec-samples spec, schemaVersion 1)")
    scs.add_argument("--out", required=True)
    spt = server.add_parser("protocol-tools")
    spt.add_argument("--out", required=True)
    sms = server.add_parser("migration-state")
    sms.add_argument("--compose", required=True)
    sms.add_argument("--project-name", required=True)
    sms.add_argument("--owner", required=True, choices=("login", "server", "chat", "world", "billing"))
    sri = server.add_parser("runtime-inspect")
    sri.add_argument("--compose", required=True)
    sri.add_argument("--project-name", required=True)
    sri.add_argument("--gateway-port", required=True, type=int)
    sma = server.add_parser("migration-apply")
    sma.add_argument("--project", required=True)
    sma.add_argument("--plan", required=True)
    sma.add_argument("--compose", required=True)
    sma.add_argument("--project-name", required=True)
    sma.add_argument("--owner", required=True, choices=("login", "server", "chat", "world", "billing"))
    sma.add_argument("--expected-state", required=True)


@actions.handle("server")
def _server(a):
    from grea.development import server_go as server
    from grea.kernel.errors import fail
    from grea.kernel.io import load, read

    if a.action in server.RETIRED:
        fail("SERVER_ACTION_RETIRED", a.action, f"grea server {a.action} belonged to the pre-framework seed. " + server.RETIRED[a.action])
    if a.action == "toolchain":
        return server.toolchain_inspect()
    if a.action == "inspect":
        return server.inspect(a.project)
    if a.action == "generate":
        from grea.features.server.server_go_project import generate as scaffold
        return scaffold(a.out, **server.scaffold_identity(load(read(a.spec))))
    if a.action == "protocol-diff":
        return server.protocol_diff(a.before, a.after)
    if a.action == "build-local":
        from grea.development.server_local import build
        return build(a.project, a.package, a.out)
    if a.action == "local-bundle":
        from grea.development.server_local import build
        return build(a.project, a.package, a.out, platform=a.target, bundle=a.bundle)
    if a.action == "stack":
        from grea.development.server_stack import generate as stack
        return stack(a.project, a.package, a.out, a.port_single, a.port_distributed, a.game)
    if a.action == "verify-local-run":
        from grea.development.server_local_trace import verify
        return verify(a.manifest, a.trace)
    if a.action == "framework-sync":
        from grea.development.server_framework import sync
        return sync(a.project, a.version)
    if a.action == "framework-check":
        from grea.development.server_framework import check
        return check(a.project)
    if a.action == "rewrite-plan":
        from grea.development.rewrite import goserver
        return goserver.create(a.project, a.spec, a.output, dict(jobs=a.jobs, agent=a.agent, model=a.model, effort=a.effort,
                                                                timeoutMinutes=a.timeout_minutes))
    if a.action == "config-build":
        from grea.development.server_config import build as config_build
        return config_build(a.schema, a.root, a.data, a.out, a.csharp_out)
    if a.action == "config-excel":
        from grea.development import server_config
        if a.direction == "export":
            return server_config.excel_export(a.data, a.workbook)
        return server_config.excel_import(a.workbook, a.data)
    if a.action == "unity-client":
        from grea.development.server_config import unity_client
        return unity_client(a.project)
    if a.action == "codec-extract":
        from grea.development.recovered_codec import extract
        document = extract(a.sources, a.out)
        return {"contract": document["contract"], "out": a.out, "sources": document["sources"], "summary": document["summary"]}
    if a.action == "codec-go":
        from grea.development.recovered_codec_go import generate as codec_go
        return codec_go(a.description, a.out, a.package, a.root, a.member, a.prefix)
    if a.action == "codec-proto":
        from grea.development.recovered_codec_proto import generate as codec_proto
        return codec_proto(a.description, a.out, a.mapping_out, a.package, a.go_package, a.codec_import,
                           a.root, a.member, groups=a.groups, import_prefix=a.import_prefix)
    if a.action == "codec-samples":
        from grea.development.recovered_codec_samples import run as codec_samples
        return codec_samples(a.description, a.sources, a.support, a.spec, a.out)
    if a.action == "protocol-tools":
        return server.prepare_protocol_tools(a.out)
    return server.build_diagnostics(a.project, a.package)


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


