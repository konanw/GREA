"""Regression contracts for the module CLI, declared parameters and MCP execution."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from grea.commands.catalog import commands
from grea.development.implementation import identity
from grea.features.catalog import MODULES
from grea.commands.interface import route
from grea.common import package_root

CHECKOUT = Path(__file__).resolve().parents[2]
CLI = [sys.executable, "-m", "grea.cli"]


def checkout_environment():
    # The MCP server runs tool subprocesses from a separate receipt directory.
    return {"PYTHONPATH": str(CHECKOUT / "src"), "PYTHONDONTWRITEBYTECODE": "1", "GREA_HOME": str(CHECKOUT)}


def checkout_mcp():
    return Client(StdioServerParameters(
        command=CLI[0], args=[*CLI[1:], "mcp"], cwd=CHECKOUT, env=checkout_environment(),
    ), read_timeout_seconds=30)


def run(args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        rc = route(args)
    return rc, json.loads(output.getvalue())


class ModuleCliTests(unittest.TestCase):
    def test_generated_catalog_matches_all_executable_commands(self):
        data = json.loads((package_root() / "schemas/commands.json").read_text())
        self.assertEqual(set(data["modules"]), set(MODULES))
        self.assertEqual(data["commands"], [cmd.describe() for _, cmd in sorted(commands().items())])
        self.assertEqual(set(data["modules"]), {c.module for c in commands().values()})
        for cmd in commands().values():
            self.assertEqual(cmd.parser.prog, f"grea {cmd.module} {cmd.name}")

    def test_request_file_flags_and_core_schema_have_the_same_meaning(self):
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp) / "args.json"
            req.write_text('{"module":"prefab","action":"recover"}')
            rc, file = run(["--request",str(req),"system","command-catalog"])
            rc2, inline = run(["system","command-catalog","--module","prefab","--action","recover"])
            self.assertEqual((rc,rc2),(0,0))
            self.assertEqual(file["result"]["result"],inline["result"]["result"])
            for invalid in ('{"module":"x","module":"y"}','{"unknown":42}', '{"module":[]}'):
                req.write_text(invalid)
                rc, receipt = run(["--request",str(req),"system","command-catalog"])
                self.assertEqual((rc, receipt["status"], receipt["exit_code"]),(2,"error",2))

    def test_output_alias_and_invalid_input_before_mutation(self):
        cmd = commands()["prefab","recover"]
        self.assertIs(cmd.parser._option_string_actions["--output"],cmd.parser._option_string_actions["--out"])
        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp)/"args.json"
            dest = Path(tmp)/"should-not-exist"
            req.write_text(json.dumps(dict(output=str(dest),out=str(dest))))
            rc, result = run(["--request",str(req),"prefab","recover"])
            self.assertEqual(rc,2)
            self.assertIn("Multiple spellings",result["diagnostics"])
            self.assertFalse(dest.exists())
            rc, result = run(["prefab","recover","--unexpected"])
            self.assertEqual(result["status"],"error")
            self.assertFalse(dest.exists())

    def test_flags_after_separator_remain_literal(self):
        from grea.features.adapters import helper_arguments
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument("--output","--out")
        self.assertEqual(helper_arguments(parser,["--output=a","--","--output=b"]),["--out=a","--","--output=b"])

    def test_retired_bridge_points_to_public_prefab_intake_plan(self):
        from grea.kernel.legacy_names import RETIRED_TOOLS

        bridge_id = next(tool_id for tool_id in RETIRED_TOOLS if tool_id.endswith("_bridge"))
        code, receipt = run(["system", "describe-tool", "--tool-id", bridge_id])
        error = receipt["result"]["error"]
        self.assertEqual((code, error["code"]), (2, "RETIRED_TOOL"))
        self.assertIn("grea prefab intake-plan", error["next_action"])
        self.assertIn(("prefab", "intake-plan"), commands())


class ModuleMcpTests(unittest.IsolatedAsyncioTestCase):
    def discovery_client(self):
        checkout = Path(__file__).resolve().parents[2]
        return Client(StdioServerParameters(
            command=sys.executable,
            args=["-m", "grea.cli", "mcp"],
            cwd=checkout,
            env={"PYTHONPATH": str(checkout / "src"), "PYTHONDONTWRITEBYTECODE": "1"},
        ), read_timeout_seconds=30)

    async def test_command_catalog_discovers_action_across_modules(self):
        async with self.discovery_client() as client:
            response = await client.call_tool("command_catalog", {"action": "inspect"})
            self.assertFalse(response.is_error, response.structured_content)
            expected = [cmd.describe() for (_, action), cmd in sorted(commands().items()) if action == "inspect"]
            self.assertGreater(len(expected), 1)
            self.assertEqual(response.structured_content["result"]["commands"], expected)
            rc, cli_receipt = run(["system", "command-catalog", "--action", "inspect"])
            self.assertEqual(rc, 0)
            self.assertEqual(response.structured_content["result"], cli_receipt["result"]["result"])

            exact = await client.call_tool("command_catalog", {"module": "project", "action": "inspect"})
            self.assertFalse(exact.is_error, exact.structured_content)
            self.assertEqual(exact.structured_content["result"]["commands"],
                             [commands()["project", "inspect"].describe()])
            missing = await client.call_tool("command_catalog", {"action": "no-such-action"})
            self.assertFalse(missing.is_error, missing.structured_content)
            self.assertEqual(missing.structured_content["result"]["commands"], [])
            invalid = await client.call_tool("command_catalog", {"module": "project", "action": "no-such-action"})
            self.assertEqual(invalid.structured_content["error"]["code"], "INVALID_STATE")

    async def test_stdio_advertises_help_for_all_operation_fields(self):
        async with self.discovery_client() as client:
            listed = await client.list_tools()
            missing_descriptions = {
                tool.name: [name for name, field in tool.input_schema["properties"].items()
                            if not field.get("description", "").strip()]
                for tool in listed.tools
            }
            self.assertFalse({tool: fields for tool, fields in missing_descriptions.items() if fields})

    async def test_anim_stdio_preserves_success_findings_and_errors(self):
        from grea.development.anim_reference import build

        client = checkout_mcp()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            reference = root / "reference.json"
            clip = {
                "__type__": "cc.AnimationClip",
                "_duration": 1,
                "curveData": {"props": {"position": [
                    {"frame": 0, "value": [0, 0, 0]},
                    {"frame": 1, "value": [10, 0, 0]},
                ]}},
            }
            reference.write_text(json.dumps(build(clip, fps=2)), encoding="utf-8")
            async with client:
                catalog = await client.call_tool("command_catalog", {"module": "anim"})
                self.assertEqual([cmd["action"] for cmd in catalog.structured_content["result"]["commands"]],
                                 ["compare", "extract-tweens", "reference"])
                described = await client.call_tool("describe_tool", {"tool_id": "anim"})
                self.assertEqual(described.structured_content["status"], "ok", described.structured_content)
                cli_argv = ["{python}", "-m", "grea.cli", "anim"]
                self.assertEqual(described.structured_content["result"]["tool"]["execution"]["command"], cli_argv)
                for case, positions, exit_code, status in (
                    ("match", [0, 5, 10], 0, "ok"),
                    ("difference", [0, 5, 20], 1, "partial"),
                    ("missing", None, 2, "error"),
                ):
                    with self.subTest(case=case):
                        capture = root / f"{case}.json"
                        if positions is not None:
                            frames = [dict(index=i, time=i / 2, nodes=[dict(p="Root", lp=[x, 0, 0])])
                                      for i, x in enumerate(positions)]
                            capture.write_text(json.dumps(dict(fps=2, track=["Root"], frames=frames)), encoding="utf-8")
                        output = root / f"output-{case}"
                        run_dir = root / f"receipt-{case}"
                        arguments = ["compare", "--reference", str(reference), "--test", str(capture),
                                     "--out", str(output), "--align", "start", "--no-plots"]
                        reply = await client.call_tool("run_tool", {
                            "tool_id": "anim", "arguments": arguments, "run_dir": str(run_dir),
                        })
                        envelope = reply.structured_content
                        self.assertEqual(envelope["status"], status, envelope)
                        self.assertEqual(reply.is_error, status == "error")
                        result = envelope["result"]
                        self.assertEqual(result["exit_code"], exit_code)
                        self.assertEqual(result["command"][1:], [*cli_argv[1:], *arguments])
                        self.assertEqual(json.loads((run_dir / "run.json").read_text(encoding="utf-8")), result)
                        self.assertTrue((run_dir / "stderr.log").is_file())
                        receipt = json.loads((run_dir / "stdout.log").read_text(encoding="utf-8"))
                        self.assertEqual(receipt, result["parsed_stdout"])
                        self.assertEqual((receipt["command"], receipt["status"], receipt["exit_code"]),
                                         ("anim compare", status, exit_code))
                        self.assertEqual(receipt["result"]["producer"]["implementationSha256"], identity())
                        if status == "error":
                            self.assertEqual(envelope["error"]["code"], "TOOL_FAILED")
                            self.assertIn(repr(str(capture))[1:-1], receipt["result"]["diagnostics"][0]["message"])
                            self.assertFalse(output.exists())
                        else:
                            self.assertIsNone(envelope["error"])
                            self.assertEqual(receipt["result"]["data"]["status"], "passed" if exit_code == 0 else "issues")
                            self.assertTrue((output / "anim-compare.json").is_file())

    async def test_mcp_queries_catalog_and_executes_the_same_module_as_cli(self):
        async with checkout_mcp() as client:
            session = await client.call_tool("session", {})
            self.assertEqual(Path(session.structured_content["result"]["package_root"]), CHECKOUT)
            response = await client.call_tool("command_catalog",{"module":"code","action":"query-methods"})
            actual = response.structured_content["result"]["commands"]
            self.assertEqual(actual,[commands()["code","query-methods"].describe()])
            with tempfile.TemporaryDirectory() as tmp:
                response = await client.call_tool("run_tool",{"tool_id":"system","arguments":["version"],"run_dir":str(Path(tmp)/"run")})
                self.assertFalse(response.is_error)
                observed = response.structured_content["result"]["parsed_stdout"]
                self.assertEqual(observed["result"]["producer"]["implementationSha256"], identity())
                cli = subprocess.run([*CLI, "system", "version"], cwd=CHECKOUT,
                                     env=dict(os.environ, **checkout_environment()), capture_output=True,
                                     text=True, check=True, timeout=30)
                expected = json.loads(cli.stdout)
                for key in ("product","version","command","status","exit_code"):
                    self.assertEqual(observed[key],expected[key])
                self.assertEqual(observed["result"]["producer"],expected["result"]["producer"])

    async def test_intake_plan_stdio_matches_cli_and_refuses_existing_output(self):
        from development.test_intake import _candidate, _project, _spec, _write_spec

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            candidate = _candidate(root / "candidate")
            target = _project(root / "target")
            spec = _write_spec(root / "spec.json", _spec(candidate))
            flags = ["--candidate", str(candidate), "--target", str(target), "--spec", str(spec)]
            rc, refused = run(["prefab", "intake-plan", *flags, "--output", str(root / "cli"),
                               "--out", str(root / "conflict")])
            self.assertEqual(rc, 2)
            self.assertIn("Conflicting output", refused["diagnostics"])
            self.assertFalse((root / "cli").exists())
            self.assertFalse((root / "conflict").exists())
            rc, expected = run(["prefab", "intake-plan", *flags, "--out", str(root / "cli")])
            self.assertEqual(rc, 0)
            async with checkout_mcp() as client:
                desc = await client.call_tool("command_catalog", {"module": "prefab", "action": "intake-plan"})
                self.assertEqual(desc.structured_content["result"]["commands"],
                                 [commands()["prefab", "intake-plan"].describe()])
                for attempt in range(2):
                    reply = await client.call_tool("run_tool", {
                        "tool_id": "prefab", "arguments": ["intake-plan", *flags, "--output", str(root / "mcp")],
                        "run_dir": str(root / f"run-{attempt}")})
                    receipt = reply.structured_content["result"]["parsed_stdout"]
                    self.assertEqual(receipt["result"]["producer"]["implementationSha256"], identity())
                    if attempt:
                        self.assertNotEqual(receipt["exit_code"], 0)
                        self.assertTrue(receipt["result"]["diagnostics"])
                    else:
                        self.assertEqual(receipt["status"], "ok")
                        self.assertEqual(receipt["result"]["data"]["planSha256"],
                                         expected["result"]["data"]["planSha256"])
