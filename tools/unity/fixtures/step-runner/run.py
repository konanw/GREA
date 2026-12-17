import os, subprocess, sys, json, pathlib
E = pathlib.Path(sys.argv[1]); out = E / "runs"; out.mkdir(exist_ok=True)
exe = E / os.environ.get("FIXTURE_APP", "Build/Fixture.app") / "Contents/MacOS/Project"
for name in sys.argv[2:]:
    run = out / name; run.mkdir(parents=True, exist_ok=True)
    scenario = E / f"{name}.json" if "/" in name else E / "scenarios" / f"{name}.json"
    env = dict(os.environ, GREA_STEPS_SCENARIO=str(scenario),
               GREA_STEPS_CAPTURE_DIR=str(run / "captures"), GREA_STEPS_RESULT=str(run / "result.json"),
               CFFIXED_USER_HOME=str(run / "home"))
    (run / "home").mkdir(exist_ok=True)
    try:
        code = subprocess.run([str(exe), "-batchmode", "-force-metal", "-screen-fullscreen", "0", "-screen-width", "750",
                               "-screen-height", "1334", "-logFile", str(run / "player.log")], env=env, timeout=150).returncode
    except subprocess.TimeoutExpired:
        code = "timeout"
    result = json.loads((run / "result.json").read_text()) if (run / "result.json").exists() else None
    print(name, "exit", code, result and {k: result.get(k) for k in ("status", "failedStep", "flow", "detail", "records")})
