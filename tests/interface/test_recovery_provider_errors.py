"""Exercise the recovery provider boundary through both CLIs and stdio MCP."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from grea import runner
from grea.application import dispatch
from grea.common import GreaError, envelope
from grea.host import provider_tools


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def provider_fixture(tmp_path, monkeypatch):
    entries = json.loads((ROOT / "registry.json").read_text(encoding="utf-8"))["tools"]
    entries = [entry for entry in entries if entry["id"] in {"source", "code", "assetripper", "system"}]
    (tmp_path / "registry.json").write_text(json.dumps({"tools": entries}), encoding="utf-8")
    monkeypatch.setenv("GREA_HOME", str(tmp_path))
    monkeypatch.setenv("GREA_TOOLS_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("GREA_OFFLINE", "1")
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    monkeypatch.delenv("GREA_PROVIDERS", raising=False)
    monkeypatch.delenv("GREA_SYSTEM_BIN", raising=False)
    return tmp_path


def write_recipe(root, **recipe):
    row = dict(tool_id="assetripper", version="fixture", **recipe)
    (root / "providers.lock.json").write_text(json.dumps({"providers": [row]}), encoding="utf-8")


def cli(*args):
    return subprocess.run([sys.executable, "-m", "grea.cli", *args],
                          cwd=ROOT, capture_output=True, encoding="utf-8", timeout=30)


async def mcp_attempt(root, tool_id, arguments, **limits):
    params = StdioServerParameters(command=sys.executable, args=["-m", "grea.cli", "mcp"],
                                   env=dict(os.environ), cwd=str(ROOT))
    async with Client(params, read_timeout_seconds=30) as client:
        response = await client.call_tool("run_tool", {
            "tool_id": tool_id, "arguments": arguments, "run_dir": str(root), **limits,
        })
    assert response.is_error
    return response.structured_content


@pytest.mark.parametrize("expected_code", ["PROVIDER_UNAVAILABLE", "PROVIDER_OFFLINE", "UNSUPPORTED_HOST"])
def test_recovery_provider_error_matches_public_legacy_and_mcp(provider_fixture, expected_code):
    root = provider_fixture
    if expected_code == "PROVIDER_UNAVAILABLE":
        write_recipe(root, kind="system", binary=str(root / "unconfigured-provider"),
                     install_hint="Bind the local provider before trying again.")
    else:
        asset = dict(url="https://example.invalid/provider.zip", sha256="0" * 64, entry="provider")
        host = "unsupported-fixture-host" if expected_code == "UNSUPPORTED_HOST" else "any"
        write_recipe(root, kind="download", artifacts={host: asset})
    source = root / "bundle"
    source.touch()
    output = root / "output"
    flags = ["--source", str(source), "--out", str(output)]
    public = cli("source", "export-unity", *flags)
    legacy = cli("recover", "export-unity", *flags)
    assert (public.returncode, legacy.returncode) == (2, 2), (public.stderr, legacy.stderr)
    assert public.stderr == legacy.stdout == ""
    receipt = json.loads(public.stdout)
    error = receipt["error"]
    assert error["code"] == expected_code
    assert (receipt["status"], receipt["exit_code"], receipt["result"]) == ("error", 2, None)
    assert json.loads(receipt["diagnostics"]) == json.loads(legacy.stderr) == dict(error, status="error")
    assert error["details"]
    assert error["retryable"] is False
    assert error["next_action"]
    if expected_code == "PROVIDER_UNAVAILABLE":
        assert error["next_action"] == "Bind the local provider before trying again."

    run = root / "attempt"
    mcp = asyncio.run(mcp_attempt(run, "source", ["export-unity", *flags]))
    process = mcp["result"]
    assert mcp["status"] == "error" and mcp["error"] == error
    assert (process["status"], process["exit_code"], process["reason"]) == ("error", 2, None)
    assert process["business_status"] == "error"
    assert process["parsed_stdout"] == receipt
    assert process["log_paths"] == {name: str(run / f"{name}.log") for name in ("stdout", "stderr")}
    assert json.loads(Path(process["log_paths"]["stdout"]).read_text(encoding="utf-8")) == receipt
    assert not output.exists()


@pytest.mark.parametrize("truncated", [False, True])
def test_mcp_blocked_business_receipt_and_fallback_to_logs(provider_fixture, truncated):
    root = provider_fixture
    run = root / "attempt"
    arguments = ["rewrite-status", "--run", str(root / "missing-run")]
    limits = {"max_inline_bytes": 256} if truncated else {}
    mcp = asyncio.run(mcp_attempt(run, "code", arguments, **limits))
    process = mcp["result"]
    assert mcp["status"] == process["status"] == "error"
    assert mcp["error"]["code"] == "TOOL_FAILED"
    assert mcp["error"]["retryable"] is False
    assert (process["exit_code"], process["reason"], process["inline_truncated"]) == (3, None, truncated)
    receipt = json.loads(Path(process["log_paths"]["stdout"]).read_text(encoding="utf-8"))
    assert receipt["status"] == receipt["result"]["status"] == "blocked"
    assert receipt["result"]["diagnostics"][0]["code"] == "REWRITE_RUN_MISSING"
    if truncated:
        assert process["parsed_stdout"] is None
        assert "business_status" not in process
        assert "inner_error" not in process
        assert "stdout.log" in mcp["error"]["next_action"]
    else:
        assert process["parsed_stdout"] == receipt
        assert process["business_status"] == "blocked"
        assert "prerequisite" in mcp["error"]["next_action"]


def test_unknown_tool_diagnostic_is_exposed_by_cli_and_mcp(provider_fixture):
    root = provider_fixture
    arguments = ["describe-tool", "--tool-id", "missing-provider"]
    public = cli("system", *arguments)
    assert public.returncode == 2
    expected_error = json.loads(public.stdout)["result"]["error"]
    assert expected_error["code"] == "UNKNOWN_TOOL"
    assert expected_error["details"] == {"tool_id": "missing-provider"}

    run = root / "attempt"
    mcp = asyncio.run(mcp_attempt(run, "system", arguments))
    process = mcp["result"]
    assert mcp["status"] == process["status"] == process["business_status"] == "error"
    assert mcp["error"]["code"] == "TOOL_FAILED"
    assert mcp["error"]["retryable"] is False
    assert (process["exit_code"], process["reason"]) == (2, None)
    assert process["inner_error"] == expected_error
    assert json.loads((run / "run.json").read_text(encoding="utf-8")) == process


@pytest.mark.parametrize("source,valid_envelope", [("external", True), ("grea-builtin", False)])
def test_runner_does_not_expose_untrusted_inner_error(tmp_path, monkeypatch, source, valid_envelope):
    inner = envelope("describe_tool", status="error", error=GreaError("UNKNOWN_TOOL", "Fixture error"))
    if not valid_envelope:
        del inner["schema_version"]
    outer = dict(product="grea", status="error", exit_code=2, result=inner)
    monkeypatch.setattr(runner, "tool", lambda _: {"configuration_source": source})
    monkeypatch.setattr(runner, "command", lambda *a, **kw: [
        sys.executable, "-c", f"print({json.dumps(outer)!r}); raise SystemExit(2)",
    ])

    process, _, error = runner.execute("fixture", [], str(tmp_path / "attempt"))
    assert error.code == "TOOL_FAILED"
    assert process["parsed_stdout"] == outer
    assert "inner_error" not in process


@pytest.mark.skipif(os.name != "posix", reason="Executable Java fixture uses a shebang")
@pytest.mark.parametrize("java_version", [17, 21])
def test_doctor_probes_cached_apktool_with_path_only_java(provider_fixture, monkeypatch, java_version):
    root = provider_fixture
    entries = json.loads((ROOT / "registry.json").read_text(encoding="utf-8"))["tools"]
    registry = {"tools": [entry for entry in entries if entry["id"] == "apktool"]}
    (root / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
    rows = json.loads((ROOT / "providers.lock.json").read_text(encoding="utf-8"))["providers"]
    rows = [row for row in rows if row["tool_id"] in {"java", "apktool"}]
    (root / "providers.lock.json").write_text(json.dumps({"providers": rows}), encoding="utf-8")
    apktool = provider_tools.catalog()["apktool"]
    cache = provider_tools.directory(apktool)
    cache.mkdir(parents=True)
    jar = cache / "apktool.jar"
    jar.touch()
    (cache / "installed.json").write_text(json.dumps({
        "recipe_sha256": provider_tools.identity(apktool), "entry": jar.name,
    }), encoding="utf-8")
    java = root / "java"
    calls = root / "java-calls.jsonl"
    java.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"with open({str(calls)!r}, 'a') as log:\n"
        "    print(json.dumps(sys.argv[1:]), file=log)\n"
        "if sys.argv[1:] == ['-version']:\n"
        f"    print('openjdk version \"{java_version}.0.1\"', file=sys.stderr)\n"
        "else:\n"
        "    print('fixture apktool 3.0.3')\n",
        encoding="utf-8",
    )
    java.chmod(0o755)
    monkeypatch.setenv("PATH", str(root))

    def forbid_install(*args):
        pytest.fail("Provider installation attempted during doctor")

    monkeypatch.setattr(provider_tools, "install_file", forbid_install)
    presence = dispatch("doctor", {"tool_ids": ["apktool"]})["result"]["checks"][0]
    assert not calls.exists()
    diagnostic = dispatch("doctor", {"tool_ids": ["apktool"], "probe": True})
    check = diagnostic["result"]["checks"][0]
    if java_version == 21:
        assert (diagnostic["status"], check["state"]) == ("ok", "probe_passed")
        assert check["exit_code"] == 0
        assert check["executable"] == presence["executable"] == str(java)
        assert check["output"].strip() == "fixture apktool 3.0.3"
        expected_calls = [["-version"], ["-jar", str(jar), "--version"]]
    else:
        assert (diagnostic["status"], check["state"]) == ("partial", "probe_failed")
        expected_calls = [["-version"]]
    assert calls.exists()
    assert [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()] == expected_calls
    assert not provider_tools.directory(provider_tools.catalog()["java"]).exists()


def test_discovery_and_explicit_doctor_probe_never_install(provider_fixture, monkeypatch):
    root = provider_fixture
    write_recipe(root, kind="download", artifacts={
        "any": dict(url="https://example.invalid/provider.zip", sha256="0" * 64, entry="provider"),
    })

    def forbid_install(*args):
        pytest.fail("Provider installation attempted during discovery")

    monkeypatch.setattr(provider_tools, "install_file", forbid_install)
    assert dispatch("list_tools", {"category": "provider"})["status"] == "ok"
    assert dispatch("describe_tool", {"tool_id": "assetripper"})["result"]["availability"]["state"] == "unavailable"
    assert dispatch("doctor", {"tool_ids": ["assetripper"]})["result"]["checks"][0]["state"] == "unavailable"
    diagnostic = dispatch("doctor", {"tool_ids": ["assetripper"], "probe": True})
    assert diagnostic["status"] == "partial"
    assert diagnostic["result"]["checks"][0]["state"] == "probe_failed"
    assert not (root / "cache").exists()
