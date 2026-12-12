"""Qa development command declarations and orchestration.

Algorithms and transaction guards remain in grea.development.
"""

from grea.contracts.command import StageActions

actions = StageActions("development")


@actions.declare("debug")
def _debug_parameters(sub):
    debug = sub.add_parser("debug").add_subparsers(dest="action", required=True)
    ds = debug.add_parser("start")
    ds.add_argument("--manifest", required=True)
    ds.add_argument("--expected", required=True)
    ds.add_argument("--out", required=True)
    ds.add_argument("--duration", type=int, default=3600)
    ds.add_argument("--width", type=int)
    ds.add_argument("--height", type=int)
    ds.add_argument("--observation-spec")
    ds.add_argument("--expected-observation")
    ds.add_argument("--deadline-utc")
    for name in ("inspect", "stop", "tail", "screenshot"):
        d = debug.add_parser(name)
        d.add_argument("--session", required=True)
        if name == "tail":
            d.add_argument("--lines", type=int, default=80)
        if name == "screenshot":
            d.add_argument("--input", required=True)
            d.add_argument("--expected", required=True)
    dt = debug.add_parser("target")
    dt.add_argument("--transaction", required=True)


@actions.handle("debug")
def _debug(a):
    from grea.development.debug import start, inspect_session, stop, tail, screenshot_record, inspect_native

    if a.action == "target":
        return inspect_native(a.transaction)
    if a.action == "start":
        return start(
            a.manifest,
            a.out,
            a.expected,
            a.duration,
            a.width,
            a.height,
            observation_spec=a.observation_spec,
            expected_observation=a.expected_observation,
            deadline_utc=a.deadline_utc,
        )
    if a.action == "inspect":
        return inspect_session(a.session)
    if a.action == "stop":
        return stop(a.session)
    if a.action == "tail":
        return tail(a.session, a.lines)
    return screenshot_record(a.session, a.input, a.expected)


@actions.declare("player")
def _player_parameters(sub):
    player = sub.add_parser("player").add_subparsers(dest="action", required=True)
    player_run = player.add_parser("run")
    player_run.add_argument("--manifest", required=True)
    player_run.add_argument("--out", required=True)
    player_run.add_argument("--duration", type=int, default=10)
    player_run.add_argument("--expected-manifest", required=True)
    mode = player_run.add_mutually_exclusive_group()
    mode.add_argument("--headless", action="store_true", help="Launch without a window or graphics; startup smoke only, not visual/input validation")
    mode.add_argument("--smoke", choices=("entry", "windows"), help="Run the test Player in the background with Metal and the QA smoke runtime")
    player_run.add_argument("--attempts", type=int, default=1, help="Total Player attempts for UI smoke, resuming after an interrupted case")


@actions.handle("player")
def _player(a):
    from grea.development.player import run

    return run(a.manifest, a.out, a.duration, a.expected_manifest, headless=a.headless, smoke=a.smoke, attempts=a.attempts)


@actions.declare("smoke", route="smoke")
def _smoke_parameters(sub):
    smoke = sub.add_parser("smoke").add_subparsers(dest="action", required=True)
    for name, help_text in (
        ("prepare", "Stage the QA Player smoke runtime and a pinned project C# adapter"),
        ("report", "Correlate pinned UI smoke results and optional gateway logs by UTC time window"),
    ):
        command = smoke.add_parser(name, help=help_text, description=help_text)
        for field in ("manifest", "expected-manifest", "out"):
            command.add_argument("--" + field, required=True)


@actions.handle("smoke")
def _smoke(a):
    from grea.development.qa_smoke import prepare, report

    operation = prepare if a.action == "prepare" else report
    return operation(a.manifest, a.expected_manifest, a.out)


@actions.declare("qa", route="")
def _qa_parameters(sub):
    qa = sub.add_parser("qa").add_subparsers(dest="action", required=True)
    qp = qa.add_parser("prepare")
    qp.add_argument("--spec", required=True)
    qp.add_argument("--expected-spec", required=True)
    qp.add_argument("--out")
    for action in ("launch", "collect"):
        q = qa.add_parser(action)
        for field in ("project", "build", "profile", "expected-owner"):
            q.add_argument("--" + field, required=True)
        q.add_argument("--run")
        if action == "launch":
            q.add_argument("--duration", type=int, default=60)
        else:
            q.add_argument("--out")
    for action in ("inspect-instance", "bind"):
        q = qa.add_parser(action)
        for field in ("project", "build", "profile", "expected-owner", "run", "out"):
            q.add_argument("--" + field, required=True)
        if action == "bind":
            q.add_argument("--backend", default="macos-native-ax-pid/1")
            q.add_argument("--window", type=int)
    qi = qa.add_parser("input")
    for field in ("session", "expected-session", "spec", "expected-spec", "out"):
        qi.add_argument("--" + field, required=True)
    qvp = qa.add_parser("virtual-prepare")
    for field in ("spec", "expected-spec", "out"):
        qvp.add_argument("--" + field, required=True)
    qvb = qa.add_parser("virtual-bind")
    for field in ("project", "build", "profile", "expected-owner", "run", "channel", "expected-channel", "out"):
        qvb.add_argument("--" + field, required=True)
    pi = qa.add_parser("play-install", help="Install the batch-Editor Play Mode probe into a Unity project (Assets/GreaDevelopmentPlayProbe).")
    pi.add_argument("--project", required=True)
    pr = qa.add_parser("play-remove", help="Remove the Play Mode probe helper folder.")
    pr.add_argument("--project", required=True)
    pr.add_argument("--force", action="store_true", help="Remove a helper of another GREA version")
    pp = qa.add_parser("play-run", help="Run scenarios in a batch Editor Play Mode, each in a fresh Editor over one isolated save folder.")
    pp.add_argument("--project", required=True)
    pp.add_argument("--editor", required=True)
    pp.add_argument("--scenario", action="append", required=True, help="Closed qa scenario; targets and conditions name hierarchy paths")
    pp.add_argument("--scenario-sha256", action="append", required=True)
    pp.add_argument("--out", required=True)
    pp.add_argument("--scene", help="Scene asset path (default: first enabled build scene)")
    pp.add_argument("--viewport", default="750x1334", help="<width>x<height> Play Mode rendering resolution")
    pp.add_argument("--server-binary", help="GREA server binary started as `companion` for each scenario")
    pp.add_argument("--server-bundle", help="Its local-profile bundle directory")
    pp.add_argument("--route", help="Project route spec connecting the recovered client's HTTP and WebSocket to that server")
    pp.add_argument("--idle-seconds", type=int, default=600)
    pc = qa.add_parser("play-compare", help="Compare the snapshots of two play runs: visible nodes, text, sprites, rectangles, pixels.")
    pc.add_argument("--before", required=True)
    pc.add_argument("--after", required=True)
    pc.add_argument("--out", required=True)
    pc.add_argument("--tolerance", type=float, default=2.0, help="Pixels a node rectangle may move")
    pc.add_argument("--ignore", action="append", default=[], help="Node-path regular expression to leave out (values that change every run)")
    suite_help = "Run a background Player progression suite with isolated saves and cold readbacks"
    suite = qa.add_parser("progression-suite", help=suite_help, description=suite_help)
    suite.add_argument("--manifest", required=True, help="Progression suite JSON manifest")
    suite.add_argument("--out", required=True, help="New directory for suite evidence and results")
    suite.add_argument("--only", nargs="+", metavar="ID", help="Run the specified case IDs")
    suite.add_argument("--tag", action="append", help="Run cases with any of these tags (repeatable)")
    suite.add_argument("--baseline", help="Previous results.json to reuse")
    for action in ("virtual-input", "virtual-status", "virtual-stop"):
        qv = qa.add_parser(action)
        for field in ("session", "expected-session", "out"):
            qv.add_argument("--" + field, required=True)
        if action == "virtual-input":
            for field in ("spec", "expected-spec"):
                qv.add_argument("--" + field, required=True)


@actions.handle("qa")
def _qa(a):
    if a.action == "progression-suite":
        from grea.development.qa_progression import run

        return run(a.manifest, a.out, only=a.only, tags=a.tag, baseline=a.baseline)
    if a.action.startswith("play-"):
        from grea.development import play_probe as play

        if a.action == "play-install":
            return play.install(a.project)
        if a.action == "play-remove":
            return play.remove(a.project, force=a.force)
        if a.action == "play-compare":
            return play.compare(a.before, a.after, a.out, a.tolerance, a.ignore)
        if len(a.scenario) != len(a.scenario_sha256):
            from grea.kernel.errors import fail

            fail("PLAY_PROBE_SCENARIO", "scenario-sha256", "One --scenario-sha256 per --scenario")
        width, _, height = a.viewport.partition("x")
        server = (a.server_binary, a.server_bundle) if a.server_binary or a.server_bundle else None
        return play.run(a.project, list(zip(a.scenario, a.scenario_sha256)), a.out, a.editor, scene=a.scene,
                        idle_seconds=a.idle_seconds, viewport=(int(width), int(height)), server=server, route=a.route)
    if a.action.startswith("virtual-"):
        from grea.development import qa_virtual_pointer as virtual

        if a.action == "virtual-prepare":
            return virtual.prepare(a.spec, a.expected_spec, a.out)
        if a.action == "virtual-bind":
            return virtual.bind(
                a.project, a.build, a.profile, a.expected_owner, a.run, a.channel, a.expected_channel, a.out
            )
        if a.action == "virtual-input":
            return virtual.input_event(a.session, a.expected_session, a.spec, a.expected_spec, a.out)
        if a.action == "virtual-status":
            return virtual.status(a.session, a.expected_session, a.out)
        if a.action == "virtual-stop":
            return virtual.stop(a.session, a.expected_session, a.out)
    from grea.development.qa_runtime import prepare, launch, collect
    from grea.development.qa_binding import inspect_instance, bind, input_event

    if a.action == "prepare":
        return prepare(a.spec, a.expected_spec, a.out)
    if a.action == "launch":
        return launch(a.project, a.build, a.profile, a.expected_owner, a.duration, a.run)
    if a.action == "inspect-instance":
        return inspect_instance(a.project, a.build, a.profile, a.expected_owner, a.run, a.out)
    if a.action == "bind":
        return bind(a.project, a.build, a.profile, a.expected_owner, a.run, a.out, a.window, a.backend)
    if a.action == "input":
        return input_event(a.session, a.expected_session, a.spec, a.expected_spec, a.out)
    return collect(a.project, a.build, a.profile, a.expected_owner, a.run, a.out)


@actions.declare("ui-smoke")
def _ui_smoke_parameters(sub):
    smoke = sub.add_parser("ui-smoke").add_subparsers(dest="action", required=True)
    stage = smoke.add_parser("stage", help="Stage a Unity window smoke runtime and project configuration")
    for flag in ("project", "config", "out"):
        stage.add_argument("--" + flag, required=True)
    stage.add_argument("--replace-driver", help="Project-relative path of an existing smoke driver to replace")
    stage.add_argument("--overlay", help="Project source overlay for optional lifecycle hooks")

    run = smoke.add_parser("run", help="Run or resume a background macOS window smoke")
    for flag in ("app", "config", "out"):
        run.add_argument("--" + flag, required=True)
    run.add_argument("--duration", type=int, default=14400, help="Total time budget in seconds for this invocation")
    run.add_argument("--attempts", type=int, default=40, help="Maximum Player processes in this invocation")
    run.add_argument("--idle-timeout", type=int, default=240, help="Seconds without Player progress before recycling it")
    run.add_argument("--cases-per-process", type=int, default=0, help="Set to 1 for a cold Player per window")
    run.add_argument("--server-bin", help="Optional local server executable (fallback GREA_SERVER_BIN)")
    run.add_argument("--server-arg", action="append", help="Repeatable server argument")
    run.add_argument("--server-ready-prefix", help="Wait for this stdout prefix and forward the remainder to the Player")
    run.add_argument("--server-ready-env", help="Player environment variable for the readiness payload")
    run.add_argument("--server-ready-timeout", type=int, default=30)

    report = smoke.add_parser("report", help="Summarize window results and compare prior observations")
    report.add_argument("--input", required=True, help="Run directory or legacy windows.jsonl")
    report.add_argument("--baseline", help="Previous report.json, run directory or legacy windows.jsonl")
    report.add_argument("--out", required=True)


@actions.handle("ui-smoke")
def _ui_smoke(a):
    from grea.development import ui_smoke

    if a.action == "stage":
        return ui_smoke.stage(a.project, a.config, a.out, a.replace_driver, a.overlay)
    if a.action == "report":
        from grea.development.ui_smoke_report import report

        return report(a.input, a.baseline, a.out)
    from grea.development.ui_smoke_run import run

    return run(a)


@actions.declare("viewport")
def _viewport_parameters(sub):
    viewport = sub.add_parser("viewport").add_subparsers(dest="action", required=True)
    stage = viewport.add_parser("stage", help="Stage the GreaViewport runtime assembly for background Players")
    stage.add_argument("--project", required=True)
    stage.add_argument("--out", required=True)
    player = viewport.add_parser("player", help="Copy a background Player and retarget its game Screen reads")
    player.add_argument("--app", required=True)
    player.add_argument("--out", required=True)
    player.add_argument("--viewport", default="750x1334", help="Emulated WIDTHxHEIGHT recorded in the receipt")


@actions.handle("viewport")
def _viewport(a):
    from grea.development import viewport

    if a.action == "stage":
        return viewport.stage(a.project, a.out)
    return viewport.player(a.app, a.out, a.viewport)


ROUTES = actions.routes
register = actions.register
dispatch = actions.dispatch


