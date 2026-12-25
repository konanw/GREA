"""Run the steps of a flow as existing public commands, and continue after the last verified one.

Every step is a separate ``python -m grea.cli`` process, so it behaves exactly as when a user runs it, keeps its own
receipt and can own signal handlers. A step is judged by the fields of its receipt, not by its exit code: several
commands return ``partial`` both for "finished, with follow-up work" and for "not finished".

Layout of a run directory::

    flow.json                       the request, what was inferred from the source, the GREA version (never changed)
    state.json                      per-step results, updated atomically
    steps/02-convert/attempt-1/     receipt.json, stderr.log and the command's own output directory
    report.json, report.md          the last result
    worker.log, stop.json           output of a background run, and the request to stop a run
"""

import contextlib
import json
import os
import shlex
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from grea import __file__ as package_file
from grea import __version__
from grea.contracts.flow import DOCUMENT, EXIT, REPORT, STATE
from grea.host import processes
from grea.host.files import atomic_write, lock_descriptor
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, sha

RECEIPT_BYTES = 128 * 1024 * 1024
STATUS_TEXT = {"ok": "完成", "partial": "部分完成", "error": "失败", "blocked": "需要处理", "planned": "待执行",
               "running": "进行中", "interrupted": "已中断"}
BASIS_TEXT = {"declared": "用户指定", "evidence": "来源证据", "assumed": "推断，请核对", "installed": "本机已安装"}


@dataclass
class Outcome:
    """What a step's receipt proves. ``retry`` asks for a fresh attempt of the same step."""

    status: str
    outputs: dict = field(default_factory=dict)
    follow_ups: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    failure: dict | None = None
    retry: bool = False


@dataclass
class Step:
    """``command(flow, directory)`` builds the argv after ``grea``; ``judge(receipt, flow, directory)`` an Outcome.

    ``inputs(flow)`` identifies what the result depends on. A finished step is reused only while that identity and the
    files named by ``verify(outputs)`` (path -> SHA-256) are unchanged. ``recheck(flow)`` returns a failure when a step
    that already ran cannot be repeated from the same inputs.
    """

    id: str
    command: object
    judge: object
    inputs: object
    verify: object = staticmethod(lambda outputs: {})
    recheck: object = staticmethod(lambda flow: None)
    attempts: int = 1


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def issue(code, message, **extra):
    return dict(code=code, message=message, **{key: value for key, value in extra.items() if value is not None})


def announce(text):
    """Progress for a person at the terminal; the command layer keeps stderr and prints one JSON receipt at the end."""
    if sys.__stderr__ is not None:
        with contextlib.suppress(OSError, ValueError):
            print(text, file=sys.__stderr__, flush=True)


class Stopped(Exception):
    """The run was asked to stop while a step was running."""


def environment():
    """What a GREA process of the same installation needs."""
    return dict(os.environ, PYTHONPATH=str(Path(package_file).parent.parent), PYTHONUTF8="1", PYTHONIOENCODING="utf-8")


def execute(argv, directory, locks=(), stopping=lambda: False, launched=lambda pid: None):
    """Run one public command and return its receipt. When the run is stopped, the command may clean up first.

    The child inherits the run's locks, so a step that outlives a killed flow still keeps a second run away. Windows
    cannot pass a lock on; there the child's job ends it together with the flow.
    """
    with (directory / "receipt.json").open("xb") as out, (directory / "stderr.log").open("xb") as err:
        child = processes.Child([sys.executable, "-m", "grea.cli", *argv], directory, environment(), out, err,
                                locks)
        try:
            launched(child.pid)
            while (code := child.wait(0.5)) is None:
                if stopping():
                    child.interrupt(60)
                    raise Stopped
        except KeyboardInterrupt:
            child.interrupt(60, signalled=True)
            raise
        finally:
            child.close()
    try:
        receipt = load(read(directory / "receipt.json", max_bytes=RECEIPT_BYTES))
    except (ValueError, OSError):
        receipt = None
    if not isinstance(receipt, dict):
        receipt = dict(status="error", exit_code=code, result=None,
                       diagnostics="The command ended without a receipt; see stderr.log.")
    return receipt


def receipt_failure(receipt, fallback):
    """The most specific error a command reported."""
    error = receipt.get("error")
    if not isinstance(error, dict):
        with contextlib.suppress(ValueError, TypeError):
            error = json.loads(receipt.get("diagnostics") or "")
    if not isinstance(error, dict):
        error = {}
    result = receipt.get("result") if isinstance(receipt.get("result"), dict) else {}
    rows = result.get("diagnostics") if isinstance(result.get("diagnostics"), list) else []
    row = rows[0] if rows and isinstance(rows[0], dict) else {}
    return issue(str(error.get("code") or row.get("code") or fallback),
                 str(error.get("message") or row.get("message") or receipt.get("diagnostics") or "命令没有完成，请看 stderr.log。")[:2000])


class Flow:
    def __init__(self, root, document, steps):
        self.root, self.document, self.steps = root, document, steps
        self.request, self.source = document["request"], document["source"]
        self.state = self.stored()
        self.locks, self.session, self.stop_signal = (), None, False

    # -- persistence ---------------------------------------------------------------------------------------------

    @classmethod
    def create(cls, root, document, steps):
        document = dict(document, greaVersion=__version__, createdUtc=now())
        if root.exists():
            fail("FLOW_OUTPUT_EXISTS", root, "输出目录已存在。继续上次的流程用 run-resume，重新开始请换一个新目录。")
        root.mkdir(parents=True)
        atomic_write(root / "flow.json", encoded(document))
        (root / ".lock").touch()
        return cls(root, document, steps)

    @staticmethod
    def document_at(root):
        path = root / "flow.json"
        if not path.is_file():
            fail("FLOW_NOT_FOUND", root, "这里没有流程记录（缺 flow.json）。")
        return load(read(path))

    def stored(self):
        """The state on disk. Another process may be replacing the file at this moment, which Windows reports."""
        path = self.root / "state.json"
        for remaining in reversed(range(20)):
            try:
                return load(read(path)) if path.is_file() else dict(contract=STATE, steps={}, settings={})
            except OSError:
                if not remaining:
                    raise
                time.sleep(0.1)

    @staticmethod
    def busy(root):
        """Whether a run, or a step that outlived its run, holds this directory."""
        with (root / ".lock").open("rb") as stream:
            try:
                lock_descriptor(stream.fileno(), write=False, blocking=False)
            except BlockingIOError:
                return True
        return False

    @contextlib.contextmanager
    def locked(self, token=None, detached=False):
        """Own the run directory. The state names the owning process, so another one can watch and stop it."""
        with (self.root / ".lock").open("rb") as stream:
            for remaining in reversed(range(20)):
                try:
                    lock_descriptor(stream.fileno(), blocking=False)
                    break
                except BlockingIOError:  # A status query holds the lock for an instant.
                    if not remaining:
                        fail("FLOW_RUNNING", self.root, "这个流程正在运行，或上次启动的步骤还没有退出。"
                             "用 run-status 查看，用 run-stop 停止。")
                    time.sleep(0.1)
            self.locks = (stream.fileno(),)
            settings, self.state = self.state["settings"], self.stored()
            self.state["settings"].update(settings)
            self.session = self.state["session"] = dict(
                token=token or uuid.uuid4().hex, pid=os.getpid(), started=processes.started(os.getpid()),
                detached=detached, independent=detached and processes.independent(), startedUtc=now())
            self.save()
            try:
                yield
            finally:
                self.session["endedUtc"] = now()
                self.save()
                self.locks = ()

    def stopping(self):
        """A signal to this process, or a request that names this very run; an older request no longer counts."""
        if self.stop_signal:
            return True
        try:
            return load(read(self.root / "stop.json")).get("token") == self.session["token"]
        except (OSError, ValueError):
            return False

    def save(self):
        self.state["updatedUtc"] = now()
        self.write("state.json", encoded(self.state))

    def write(self, name, content):
        for remaining in reversed(range(50)):
            try:
                return atomic_write(self.root / name, content)
            except PermissionError:  # Windows refuses to replace a file while a status query reads it.
                if os.name != "nt" or not remaining:
                    raise
                time.sleep(0.1)

    def record(self, step_id):
        return self.state["steps"].get(step_id, {})

    def setting(self, name):
        """A request value, or what a later run-resume replaced it with."""
        return self.state["settings"].get(name) or self.request[name]

    def outputs(self, step_id):
        return self.record(step_id).get("outputs", {})

    # -- execution -----------------------------------------------------------------------------------------------

    def key(self, step):
        return sha(encoded(dict(greaVersion=__version__, inputs=step.inputs(self))))

    def reusable(self, step):
        row = self.record(step.id)
        if row.get("status") not in ("ok", "partial") or row.get("key") != self.key(step):
            return False
        for path, digest in step.verify(row["outputs"]).items():
            try:
                if sha(read(Path(path), max_bytes=RECEIPT_BYTES)) != digest:
                    return False
            except (OSError, ValueError):
                return False
        return True

    def known_step(self, start):
        if start is not None and start not in [step.id for step in self.steps]:
            fail("FLOW_STEP", start, "步骤名应为：" + "、".join(step.id for step in self.steps))

    def turn(self):
        """What a flow holds besides its own directory while its steps run."""
        return contextlib.nullcontext()

    def text(self, result):
        return markdown(result)

    def run(self, *, stop_after=None, start=None, token=None, detached=False):
        self.known_step(start)
        with self.locked(token, detached), self.turn():
            fresh = False
            for number, step in enumerate(self.steps, 2):  # Step 1 is the identification that created the run.
                fresh = fresh or step.id == start or not self.reusable(step)
                if not fresh:
                    announce(f"[{number}/{len(self.steps) + 1}] {step.id}：沿用上次结果")
                elif (step.id != start and self.adopt(step, number) or self.perform(step, number)) not in ("ok", "partial"):
                    return self.report()
                if step.id == stop_after:
                    break
            return self.report()

    def adopt(self, step, number):
        """Judge a step whose command finished after the flow itself had ended, instead of running it again."""
        row = self.record(step.id)
        if row.get("status") != "running" or row.get("key") != self.key(step) or "directory" not in row:
            return None
        directory = self.root / row["directory"]
        try:
            receipt = load(read(directory / "receipt.json", max_bytes=RECEIPT_BYTES))
        except (OSError, ValueError):
            return None  # The command was cut off before it wrote its receipt.
        ended = datetime.fromtimestamp((directory / "receipt.json").stat().st_mtime, timezone.utc)
        row["seconds"] = max(0.0, round((ended - datetime.fromisoformat(row["startedUtc"].replace("Z", "+00:00"))).total_seconds(), 1))
        self.settle(step, row, receipt, directory)
        if row["status"] not in ("ok", "partial"):
            return None
        announce(f"[{number}/{len(self.steps) + 1}] {step.id}：采用上次已完成的结果")
        return row["status"]

    def settle(self, step, row, receipt, directory):
        """Store what the receipt proves and tell whether the step asks for another attempt."""
        try:
            outcome = step.judge(receipt, self, directory)
        except (OSError, ValueError, KeyError, TypeError) as error:
            outcome = Outcome("error", failure=issue("RESULT_UNREADABLE", "命令结束了，但结果文件缺失或无法读取："
                                                     f"{type(error).__name__}: {error}"[:1000]))
        row.update(status=outcome.status, outputs=outcome.outputs, followUps=outcome.follow_ups, facts=outcome.facts)
        if outcome.failure:
            row["failures"].append(outcome.failure)
        self.save()
        return outcome.retry

    def perform(self, step, number):
        """Attempt one step; later results no longer match it, so they are dropped from the state first."""
        position = [item.id for item in self.steps].index(step.id)
        for later in self.steps[position + 1:]:
            self.state["steps"].pop(later.id, None)
        parent = self.root / "steps" / f"{number:02d}-{step.id}"
        row = dict(status="running", key=self.key(step), inputs=step.inputs(self), outputs={}, failures=self.record(step.id).get("failures", []), seconds=0)
        row["attempts"] = len(list(parent.glob("attempt-*"))) if parent.is_dir() else 0
        self.state["steps"][step.id] = row
        if row["attempts"] and (failure := step.recheck(self)):
            row.update(status="error", command=[], failures=[*row["failures"], failure])
            self.save()
            return row["status"]
        for remaining in reversed(range(step.attempts)):
            row["attempts"] += 1
            directory = parent / f"attempt-{row['attempts']}"
            directory.mkdir(parents=True)
            argv = [str(part) for part in step.command(self, directory)]
            row.update(status="running", command=["grea", *argv], directory=directory.relative_to(self.root).as_posix(),
                       startedUtc=now())
            self.save()
            announce(f"[{number}/{len(self.steps) + 1}] {step.id}：开始" + (f"（第 {row['attempts']} 次）" if row["attempts"] > 1 else ""))
            started = time.monotonic()
            try:
                receipt = self.launch(argv, directory, row)
            except (KeyboardInterrupt, Stopped) as error:
                if self.session["detached"] and os.name != "nt":  # A background run owns its whole process group.
                    processes.end_all([(pid, processes.started(pid)) for pid in processes.group(os.getpgrp())
                                       if pid != os.getpid()])
                row.update(status="interrupted", seconds=round(row["seconds"] + time.monotonic() - started, 1))
                row["failures"].append(issue("STOPPED", "按要求停止。") if isinstance(error, Stopped) and not self.stop_signal
                                       else issue("INTERRUPTED", "运行被中断。"))
                self.save()
                return row["status"]
            row["seconds"] = round(row["seconds"] + time.monotonic() - started, 1)
            retry = self.settle(step, row, receipt, directory)
            announce(f"[{number}/{len(self.steps) + 1}] {step.id}：{STATUS_TEXT[row['status']]}，{row['seconds']:.0f} 秒")
            if not (retry and remaining):
                break
        return row["status"]

    def launch(self, argv, directory, row):
        return execute(argv, directory, self.locks, self.stopping, lambda pid: self.launched(row, pid))

    def launched(self, row, pid):
        """Remember the step's process: it can outlive a run that was killed."""
        row["process"] = dict(pid=pid, started=processes.started(pid))
        self.save()

    # -- result --------------------------------------------------------------------------------------------------

    def report(self):
        return self.publish(self.summary())

    def summary(self):
        """Summarise the state. Only the last step's success makes the product complete."""
        rows = [(step, self.record(step.id)) for step in self.steps]
        statuses = [row.get("status", "planned") for _, row in rows]
        failed = next((row for _, row in rows if row.get("status") in ("error", "blocked", "interrupted", "running")), None)
        if failed:
            status = "blocked" if failed["status"] == "blocked" else "error"
        else:
            status = "partial" if "partial" in statuses else "ok"
        complete = all(value == "ok" for value in statuses)
        # A run the user asked to stop early is a successful command without a finished product.
        unfinished = "planned" in statuses or failed is not None
        facts, follow_ups, product, files = {}, [], None, {}
        for _, row in rows:
            facts.update(row.get("facts", {}))
            follow_ups.extend(row.get("followUps", []))
            outputs = row.get("outputs", {})
            product = outputs.get("player") or outputs.get("project") or outputs.get("product") or product
            files.update(outputs.get("productFiles", {}))
        steps = [dict(id="identify", status="ok", attempts=1, command=[], outputs=dict(sourceSha256=self.source["sha256"])
                      if "sha256" in self.source else dict(projectStateSha256=self.source["stateSha256"]))]
        for step, row in rows:
            if not row:
                steps.append(dict(id=step.id, status="planned", attempts=0, command=[]))
                continue
            steps.append({key: row[key] for key in ("status", "attempts", "command", "seconds", "startedUtc", "directory",
                                                    "inputs", "outputs", "failures") if key in row} | dict(id=step.id))
        resume = ["grea", "workflow", "run-resume", "--run", str(self.root)]
        result = dict(contract=REPORT, flow=self.document["flow"], status=status, greaVersion=__version__, run=str(self.root),
                      product=dict(complete=complete, path=product, facts=facts, **(dict(files=files) if files else {})),
                      inferred=[row for row in self.document["inferred"] if row["name"] not in self.state["settings"]]
                      + [dict(name=name, value=value, basis="declared") for name, value in self.state["settings"].items()],
                      steps=steps, followUps=follow_ups, notVerified=self.document["notVerified"],
                      next=resume if unfinished else None)
        if status != "ok":
            row = failed or next(row for _, row in rows if row.get("status") == "partial")
            result["reason"] = row["failures"][-1] if row.get("failures") else issue("INTERRUPTED", "运行被中断。")
        return result

    def publish(self, result):
        Draft202012Validator(DOCUMENT).validate(result)
        self.write("report.json", encoded(result))
        self.write("report.md", self.text(result).encode())
        return result, EXIT[result["status"]]


def blocked_result(flow, not_verified, reason, *, inferred=(), run="", planned=(), dry_run=False):
    """The answer of a flow that needs something from the user before it can start or continue."""
    result = dict(contract=REPORT, flow=flow, status="blocked", greaVersion=__version__, run=run, dryRun=dry_run,
                  product=dict(complete=False, path=None), inferred=list(inferred), steps=list(planned), followUps=[],
                  notVerified=list(not_verified), reason=reason, next=reason.get("command"))
    return result, EXIT["blocked"]


def shell(command):
    return subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)


def markdown(result):
    product = result["product"]
    lines = [f"# {result['flow']}：{STATUS_TEXT[result['status']]}", ""]
    if reason := result.get("reason"):
        lines += [f"原因：`{reason['code']}` {reason['message']}", ""]
    if product["path"]:
        lines += [f"{'产物' if product['complete'] else '目前的产物（未完成）'}：`{product['path']}`", ""]
    for name, path in (product.get("files") or {}).items():
        lines += [f"{name}：`{path}`", ""]
    if product.get("facts"):
        lines += ["；".join(f"{name} {value}" for name, value in product["facts"].items()), ""]
    if result["next"]:
        lines += ["继续：", "", "```sh", shell(result["next"]), "```", ""]
    lines += ["## 自动填写的值", "", "| 名称 | 值 | 依据 |", "| --- | --- | --- |"]
    for row in sorted(result["inferred"], key=lambda row: row["basis"] != "assumed"):
        proof = "；".join(row.get("evidence", []))
        lines.append(f"| {row['name']} | `{row['value']}` | {BASIS_TEXT[row['basis']]}{'：' + proof if proof else ''} |")
    lines += ["", "## 步骤", "", "| 步骤 | 结果 | 次数 | 用时（秒） | 目录 |", "| --- | --- | --- | --- | --- |"]
    for row in result["steps"]:
        lines.append(f"| {row['id']} | {STATUS_TEXT[row['status']]} | {row['attempts']} | {row.get('seconds', 0):.0f} | "
                     f"{'`' + row['directory'] + '`' if 'directory' in row else ''} |")
    for title, rows in (("失败记录", [dict(item, code=row["id"] + " / " + item["code"]) for row in result["steps"]
                                    for item in row.get("failures", [])]), ("后续工作", result["followUps"])):
        if rows:
            lines += ["", f"## {title}", ""]
            for row in rows:
                count = f"（{row['count']}）" if "count" in row else ""
                command = f"：`{shell(row['command'])}`" if "command" in row else ""
                lines.append(f"- `{row['code']}`{count} {row['message']}{command}")
    lines += ["", "## 没有验证", "", *(f"- {item}" for item in result["notVerified"])]
    commands = [row for row in result["steps"] if row["command"]]
    if commands:
        lines += ["", "## 实际执行的命令", ""]
        for row in commands:
            lines += [f"{row['id']}：", "", "```sh", shell(row["command"]), "```", ""]
    return "\n".join(lines).rstrip() + "\n"
