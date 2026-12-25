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
    suite.add_argument("--baseline", help="Previous results.json to reuse, or the unfinished.json of a suite that was killed")
    suite.add_argument("--foreground", action="store_true",
                       help="Launch visible Players (app without LSBackgroundOnly, no -batchmode) to watch the run")
    suite.add_argument("--workers", type=int, help="Maximum parallel Players for this run")
    suite.add_argument("--rerun", type=int, metavar="N",
                       help="Run failed cases again up to N times (0-5) after the first pass, overriding runner.rerun.max")
    suite.add_argument("--capture-windows", action="store_true",
                       help="Photograph every window the selected cases open, using runner.captureWindows or its defaults")
    suite.add_argument("--screens", action="store_true",
                       help="Photograph every window on several screens (plain, with a notch, tablet), find what does not fit and put the "
                            "pictures side by side, using runner.screens or its defaults")
    suite.add_argument("--font", metavar="FILE", help="TrueType font for titles on the sheets of --screens that are not ASCII")
    suite.add_argument("--scene-budget", metavar="FILE", help="grea-scene-budget/1 JSON: measure its views and idle time at the steps they name; "
                       "judge the result with grea project scene-check --measured")
    screens = qa.add_parser("screens-report", help="Judge pages photographed on several screens again, with other limits or from several runs")
    screens.add_argument("--input", required=True, action="append",
                         help="Suite results.json or its directory, or a screens.jsonl; repeat it to put runs with different screens together")
    screens.add_argument("--config", help="Screens, limits, expected pages and what to leave out, as in runner.screens (default: three screens)")
    screens.add_argument("--font", metavar="FILE", help="TrueType font for titles on the sheets that are not ASCII")
    screens.add_argument("--out", required=True, help="New directory for the sheets, index.html, findings.md and screens.json")
    audit = qa.add_parser("text-audit", help="Find raw text IDs, unfilled placeholders and program values shown to the player")
    audit.add_argument("--results", required=True, action="append", help="Suite results.json or its directory (repeatable)")
    audit.add_argument("--pattern", action="append", default=[], metavar="ID=REGEX",
                       help="Extra text a player should never see, e.g. missing-text='not in text table' (repeatable)")
    audit.add_argument("--ignore", action="append", default=[], metavar="REGEX", help="Displayed text to accept (repeatable)")
    audit.add_argument("--out", required=True, help="New directory for text-audit.json and text-audit.md")
    captures = qa.add_parser("captures-compare", help="Pair the pictures of two suite runs and rank them by change")
    captures.add_argument("--old", required=True, help="Earlier suite results.json or its directory")
    captures.add_argument("--new", required=True, help="Later suite results.json or its directory")
    captures.add_argument("--per-window", type=int, default=2, help="Most changed pairs shown for one window (default 2)")
    captures.add_argument("--limit", type=int, default=200, help="Pairs on the page (default 200)")
    captures.add_argument("--minimum", type=float, default=0.0, help="Hide pairs with a smaller changed share (0-1)")
    captures.add_argument("--out", required=True, help="New directory for index.html and captures-compare.json")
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

        return run(a.manifest, a.out, only=a.only, tags=a.tag, baseline=a.baseline, foreground=a.foreground,
                   workers=a.workers, rerun=a.rerun, capture_windows=a.capture_windows, screens=a.screens, font=a.font, scene_budget=a.scene_budget)
    if a.action == "screens-report":
        from grea.development.qa_screens import read_settings, report

        return report(a.input, a.out, read_settings(a.config) if a.config else None, font=a.font)
    if a.action == "text-audit":
        from grea.development.qa_text_audit import audit

        return audit(a.results, a.out, a.pattern, a.ignore)
    if a.action == "captures-compare":
        from grea.development.qa_captures_compare import compare

        return compare(a.old, a.new, a.out, per_window=a.per_window, limit=a.limit, minimum=a.minimum)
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
    report.add_argument("--text-pattern", action="append", default=[], metavar="ID=REGEX",
                        help="Extra text a player should never see (repeatable)")
    report.add_argument("--text-ignore", action="append", default=[], metavar="REGEX", help="Displayed text to accept (repeatable)")
    report.add_argument("--out", required=True)


@actions.handle("ui-smoke")
def _ui_smoke(a):
    from grea.development import ui_smoke

    if a.action == "stage":
        return ui_smoke.stage(a.project, a.config, a.out, a.replace_driver, a.overlay)
    if a.action == "report":
        from grea.development.ui_smoke_report import report

        return report(a.input, a.baseline, a.out, patterns=a.text_pattern, ignore=a.text_ignore)
    from grea.development.ui_smoke_run import run

    return run(a)


@actions.declare("report")
def _report_parameters(sub):
    p = sub.add_parser("report", help="Merge QA results into one report with failure classes and coverage")
    p.add_argument("--input", required=True, action="append",
                   help="Repeatable results.json / report.json / GREA_STEPS_RESULT file, or the directory holding one")
    p.add_argument("--inventory", help="Project inventory (grea-qa-inventory/1) of windows, protocol commands and tags")
    p.add_argument("--previous", help="Earlier report.json built from the same inputs in the same order, for comparison")
    p.add_argument("--conclusions", metavar="FILE", help="Conclusions written by qa conclude: adds the false alarms of every case, and the "
                   "failures nobody has judged yet")
    p.add_argument("--recent-days", type=int, default=30, help="Count the conclusions about failures of this many days (default 30)")
    p.add_argument("--out", required=True, help="Fresh directory for report.json and report.md")


@actions.declare("conclude")
def _conclude_parameters(sub):
    p = sub.add_parser("conclude", help="Record what you found out about a failed case: a real defect, a false alarm or an outdated test")
    p.add_argument("--results", required=True, help="results.json of qa progression-suite, or the directory holding it")
    p.add_argument("--case", required=True, metavar="ID", help="The failed case; also one that passed only when it was repeated")
    p.add_argument("--as", dest="conclusion", required=True, choices=("defect", "false-alarm", "outdated"),
                   help="defect: the game is wrong. false-alarm: the game was right, the test was unreliable. outdated: the game was changed "
                        "on purpose, the test still expects the old behaviour")
    p.add_argument("--reason", required=True, help="What was found, in one sentence")
    p.add_argument("--log", required=True, metavar="FILE", help="The project's conclusions file; created when it does not exist. A later "
                   "conclusion about the same failure corrects the earlier one")


@actions.handle("conclude")
def _conclude(a):
    from grea.development import qa_conclusions

    return qa_conclusions.conclude(a.results, a.case, a.conclusion, a.reason, a.log)


@actions.handle("report")
def _report(a):
    from grea.development import qa_report

    return qa_report.report(a.input, a.out, a.inventory, a.previous, a.conclusions, a.recent_days)


@actions.declare("steps")
def _steps_parameters(sub):
    steps = sub.add_parser("steps").add_subparsers(dest="action", required=True)
    check = steps.add_parser("check", help="Validate UI step scenarios against the GreaStepRunner rules")
    check.add_argument("--scenarios", required=True, action="append",
                       help="Repeatable scenario file or directory (searched for *.json)")
    check.add_argument("--extension", help="Project extension declaration (grea-steps-extension/1)")
    check.add_argument("--out", help="Fresh directory for report.json")
    stage = steps.add_parser("stage", help="Stage the GreaStepRunner Player runtime into a source overlay")
    stage.add_argument("--project", required=True, help="Unity project root (contains Assets and ProjectSettings)")
    stage.add_argument("--out", required=True, help="Fresh overlay directory for the runtime and apply.json")
    stage.add_argument("--directory", default="Assets/GreaSteps", help="Assets directory for the runtime")
    stage.add_argument("--replace", action="store_true", help="Replace an existing staged runtime")


@actions.handle("steps")
def _steps(a):
    from grea.development import qa_steps

    if a.action == "check":
        return qa_steps.check(a.scenarios, a.extension, a.out)
    return qa_steps.stage(a.project, a.out, a.directory, a.replace)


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


