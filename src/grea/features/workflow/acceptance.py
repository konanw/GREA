"""From a merge to the finished acceptance of a project, as one run: merge gate, the project's own commands, suites, report.

The settings of the project name the steps. Merging is grea project merge-gate, a suite is grea qa progression-suite, and
their results are joined by grea qa report. This flow adds the order, one run at a time in a working tree, continuing
after an interruption, and an answer that names what did not pass, for which commit and which package.
"""

import contextlib
import os
import time
import uuid
from pathlib import Path

from grea import __version__
from grea.contracts.acceptance import REPORT_STEP
from grea.contracts.flow import EXIT, REPORT
from grea.development import acceptance_items, acceptance_tree
from grea.development.acceptance_step import PROCESS, SEGMENTS, configuration
from grea.development.merge_gate import git
from grea.development.qa_progression import cut_off, first_failure
from grea.host import load as machine_load, processes
from grea.host.files import lock_descriptor
from grea.kernel.errors import fail
from grea.kernel.io import encoded, load, read, safe, sha, write_json

from . import acceptance_report
from .background import launch
from .flow_runner import RECEIPT_BYTES, STATUS_TEXT, Flow, Outcome, Step, Stopped, announce, issue, receipt_failure
from .to_player import suite_document

NAME = "acceptance"
EDITOR = False
CHAIN = "chain.json"
HOLDER = "grea-acceptance.lock"
SHOWN = 60
POLL_SECONDS = 5
NOT_VERIFIED = ["清单里没有写的检查", "真机和正式环境"]


def data_of(receipt):
    result = receipt.get("result")
    data = result.get("data") if isinstance(result, dict) else None
    return data if isinstance(data, dict) else None


def kept(path):
    """A record of an earlier attempt, or None when that attempt was cut off before it."""
    with contextlib.suppress(OSError, ValueError):
        return load(read(path, max_bytes=RECEIPT_BYTES))


class Acceptance(Flow):
    start, again, busy, waited = None, False, False, 0

    @property
    def tree(self):
        return Path(self.request["tree"])

    @property
    def generated(self):
        return self.request["chain"].get("generated", [])

    def segments(self, step_id):
        return self.request["segments"].get(step_id, [])

    def made(self, step_id):
        """Path and digest of what the last step before this one made for the others."""
        found = None
        for step in self.steps:
            if step.id == step_id:
                return found
            outputs = self.outputs(step.id)
            if "productSha256" in outputs:
                found = dict(path=outputs["product"], sha256=outputs["productSha256"])

    # -- one run at a time ---------------------------------------------------------------------------------------

    @contextlib.contextmanager
    def turn(self):
        """Own the working tree. A second run waits; the steps inherit the lock, so it also waits for one that outlived its run."""
        path = acceptance_tree.private(self.tree, HOLDER)
        path.touch()
        with path.open("rb") as stream:
            told = False
            while True:
                try:
                    lock_descriptor(stream.fileno(), blocking=False)
                    break
                except BlockingIOError:
                    if not told:
                        announce("这个工作目录里还有一轮没有结束，等它结束再开始。")
                        told = True
                    if self.stopping():
                        raise Stopped from None
                    time.sleep(0.5)
            self.end_orphan()
            self.locks = (*self.locks, stream.fileno())
            yield

    def end_orphan(self):
        """With the lock in our hands, the command recorded last has lost the run that would read its result."""
        path = acceptance_tree.private(self.tree, PROCESS)
        with contextlib.suppress(OSError, ValueError, KeyError):
            last = load(read(path))
            if processes.same(last["pid"], last["started"]):
                announce("上一轮被强行结束，它启动的命令还在运行，先结束它。")
                members = processes.group(last["pid"]) if os.name != "nt" else [last["pid"]]
                processes.end_all([(pid, processes.started(pid)) for pid in members])

    def run(self, *, start=None, **options):
        self.start = start
        try:
            return super().run(start=start, **options)
        except (Stopped, KeyboardInterrupt):  # while it waited, for its turn or for the load: no command was running
            step = next((step for step in self.steps if self.record(step.id).get("status") not in ("ok", "partial")), self.steps[0])
            row = self.record(step.id) or dict(key=None, inputs={}, outputs={}, seconds=0, command=[], attempts=0, failures=[])
            row.update(status="interrupted", failures=[*row["failures"], issue("STOPPED", "等待的时候按要求停止。")])
            self.state["steps"][step.id] = row
            self.save()
            return self.report()

    # -- reuse ---------------------------------------------------------------------------------------------------

    def reusable(self, step):
        """A finished step counts only for the commit it ran on, and only while what it made is still there."""
        if not super().reusable(step):
            return False
        outputs = self.outputs(step.id)
        if outputs["commit"] != acceptance_tree.head(self.tree) or outputs.get("busy"):
            return False
        if "productSha256" in outputs and outputs["productSha256"] != digest_of(outputs["product"]):
            announce(f"{step.id}：上次做好的 {outputs['product']} 不在了或被改过，重新做。")
            return False
        return True

    def attempt_before(self, directory, key):
        """The newest earlier attempt of the same step with the same inputs, back to the last one that was to start afresh."""
        for number in range(int(directory.name.rpartition("-")[2]) - 1, 0, -1):
            folder = directory.with_name(f"attempt-{number}")
            try:
                mark = load(read(folder / "identity.json"))
            except (OSError, ValueError):
                continue
            if mark["key"] == key:
                yield folder
            if mark["afresh"]:
                return

    def ready(self, step):
        """Bring the working tree to where this step starts. Returns what a person has to settle first."""
        others = acceptance_tree.changes(self.tree, self.generated)[1]
        if others:
            return issue("TREE_DIRTY", "工作目录里有没提交的改动：" + "、".join(others[:8]) + "。提交或移走以后用 run-resume 继续；"
                         "如果是步骤自己写的文件，加进清单的 generated。", count=len(others), details=others[:SHOWN])
        before = None
        for earlier in self.steps[:self.steps.index(step)]:
            folder = self.root / self.record(earlier.id).get("directory", "-") / "left"
            before = folder if folder.is_dir() else before
        if step.id in self.request["gates"]:
            before = None  # A merge needs a tree exactly like its commit.
        acceptance_tree.put_back(self.tree, self.generated, before, self.root / "set-aside" / uuid.uuid4().hex[:8])
        kind = next((row for row in self.request["chain"]["steps"] if row["id"] == step.id), {})
        if "suite" in kind:
            try:
                suite_document(self.tree / kind["suite"], self.made(step.id) and self.made(step.id)["path"])
            except (OSError, ValueError) as error:
                return issue("SUITE_INVALID", f"测试清单不能用：{error}"[:1000])
        return None

    def perform(self, step, number):
        """Run the step, and once more what failed on a busy machine, as soon as that has calmed down."""
        status = self.once(step, number)
        row = self.record(step.id)
        if not row.get("outputs", {}).get("busy"):
            return status
        announce(f"{step.id}：{row['outputs']['busy']} 条是机器忙的时候没过的，等负载降下来重跑一次。")
        row["status"] = "interrupted"  # What a run that ends while it waits leaves behind: resuming repeats them.
        self.save()
        calm = self.calm(self.limits["rerunWaitMinutes"])
        row["status"] = status
        self.save()
        if not calm:
            announce(f"{step.id}：负载一直没有降下来，没有重跑。")
            return status
        self.again = True
        try:
            return self.once(step, number)
        finally:
            self.again = False

    def once(self, step, number):
        failure = self.ready(step)
        self.busy, self.waited = False, 0
        if not failure and not self.again and self.limits and step.id in self.request["waiting"]:
            begun = time.monotonic()
            self.busy = not self.calm(self.limits["waitMinutes"])
            self.waited = round(time.monotonic() - begun)
            if self.busy and self.limits["whenBusy"] == "stop":
                failure = issue("MACHINE_BUSY", f"机器负载等了 {self.waited // 60} 分钟仍高于 {self.limits['maxLoad']:g}，按清单停下。空下来以后用 run-resume 继续。")
            elif self.busy:
                announce(f"{step.id}：机器仍然忙，照跑，一次只跑一段。")
        if failure:
            past = self.record(step.id)
            for later in self.steps[self.steps.index(step):]:
                self.state["steps"].pop(later.id, None)
            self.state["steps"][step.id] = dict(status="blocked", key=None, inputs={}, outputs={}, seconds=0, command=[],
                                                attempts=past.get("attempts", 0), failures=[*past.get("failures", []), failure])
            self.save()
            return "blocked"
        return super().perform(step, number)

    # -- the machine ---------------------------------------------------------------------------------------------

    @property
    def limits(self):
        given = self.request["chain"].get("machine")
        return given and dict({"waitMinutes": 30, "whenBusy": "one-at-a-time", "rerunWaitMinutes": 120}, **given)

    def calm(self, minutes):
        """Wait until the load is no longer above the limit. False when it still is after this time."""
        deadline, told = time.monotonic() + 60 * minutes, False
        while (value := machine_load.now()) is not None and value > self.limits["maxLoad"]:
            if time.monotonic() >= deadline:
                return False
            if not told:
                announce(f"机器负载 {value:g}，高于 {self.limits['maxLoad']:g}，最多等 {minutes:g} 分钟。")
                told = True
            if self.stopping():
                raise Stopped
            time.sleep(POLL_SECONDS)
        return True

    def launch(self, argv, directory, row):
        with machine_load.Sampler() as sampler:
            try:
                return super().launch(argv, directory, row)
            finally:
                write_json(directory / "machine.json", dict(busy=self.busy, waitedSeconds=self.waited, samples=list(sampler.rows)))

    def doubtful(self, directory, begun=None, ended=None):
        """Whether the machine was too busy in this attempt, or in a part of it, for a failure to mean anything."""
        seen = kept(directory / "machine.json")
        return bool(self.limits and seen and (seen["busy"] or machine_load.exceeded(seen["samples"], self.limits["maxLoad"], begun, ended)))

    # -- answer --------------------------------------------------------------------------------------------------

    def results(self):
        """(step id, its tests) of every step that has run so far."""
        for step in self.steps:
            outputs = self.outputs(step.id)
            if "items" in outputs:
                with contextlib.suppress(OSError, ValueError):
                    yield step.id, load(read(Path(outputs["items"]), max_bytes=RECEIPT_BYTES))

    def summary(self):
        result = super().summary()
        counts = dict(passed=0, failed=0, notRun=0, busy=0)
        rows = dict(failed=[], notRun=[])
        named = set()
        for name, found in self.results():
            for key in counts:
                counts[key] += len(found[key])
            for key in rows:
                rows[key] += [dict(step=name, **row) for row in found[key]]
            named |= {name} if found["failed"] or found["busy"] else set()
        for row in result["steps"]:  # A step without single tests, or one that broke before it had any.
            if row["status"] in ("error", "blocked", "partial", "interrupted") and row["id"] not in named:
                last = (row.get("failures") or [dict(message=STATUS_TEXT[row["status"]])])[-1]
                rows["failed"].append(dict(step=row["id"], id="", text=last["message"][:acceptance_items.TEXT]))
        counts["failed"] = len(rows["failed"])
        commit = next((row["outputs"]["commit"] for row in reversed(result["steps"]) if "commit" in row.get("outputs", {})), None)
        package = next((row["outputs"] for row in reversed(result["steps"]) if "productSha256" in row.get("outputs", {})), None)
        result["product"]["facts"] = dict(
            commit=commit, subject=git(self.tree, "log", "-1", "--format=%s", commit) if commit else None,
            packageSha256=package and package["productSha256"], counts=counts, notPassed=rows["failed"][:SHOWN], notRun=rows["notRun"][:SHOWN],
            busy=self.busy_rows(), stepsNotRun=[row["id"] for row in result["steps"] if row["status"] == "planned"],
            outsideSelection=sum(row.get("outputs", {}).get("omitted", 0) for row in result["steps"]), machine=self.machine(), comparison=None)
        if counts["busy"] and not result["next"]:
            result["next"] = ["grea", "workflow", "run-resume", "--run", str(self.root)]
        return result

    def busy_rows(self):
        """Everything that failed on a busy machine, with what the rerun said."""
        shown = []
        for name, found in self.results():
            record = self.record(name)
            first = record["outputs"].get("first") or dict(busy=[], place=None, load=None)
            state = {row["id"]: kind for kind in ("passed", "failed", "notRun", "busy") for row in found[kind]}
            now = f"{record['directory']}"
            for row in first["busy"]:
                again = state.get(row["id"], "passed" if record["status"] == "ok" else "failed")
                shown.append(dict(step=name, **row, again=again, load=first["load"], places=[first["place"], now]))
            known = {row["id"] for row in first["busy"]}
            load_now = self.load_of(self.root / record["directory"])
            shown += [dict(step=name, **row, again=None, load=load_now, places=[now]) for row in found["busy"] if row["id"] not in known]
        return shown[:SHOWN]

    def load_of(self, directory):
        return machine_load.summary((kept(directory / "machine.json") or dict(samples=[]))["samples"])

    def machine(self):
        """How busy the machine was in every step, and over all attempts together."""
        samples = [row for path in sorted(self.root.glob("steps/*/attempt-*/machine.json")) for row in (kept(path) or dict(samples=[]))["samples"]]
        steps = {step.id: self.load_of(self.root / self.record(step.id)["directory"]) for step in self.steps if "directory" in self.record(step.id)}
        return dict(processors=os.cpu_count(), limit=self.limits and self.limits["maxLoad"], load=machine_load.summary(samples),
                    steps={name: value for name, value in steps.items() if value})

    def report(self):
        result = self.summary()  # A status query needs no comparison, which reads the results of many runs.
        result["product"]["facts"]["comparison"] = acceptance_report.compare(
            acceptance_report.verdicts(self.root), self.request["previous"], not self.request["segments"])
        result, code = self.publish(result)
        announce("\n" + "\n".join(acceptance_report.answer(result)))
        return result, code

    def text(self, result):
        return acceptance_report.markdown(result)


FLOW = Acceptance


def digest_of(path):
    found = acceptance_tree.product(path)
    return found and found["sha256"]


# -- steps -------------------------------------------------------------------------------------------------------


def places(flow, row):
    return str(flow.tree / row[next(key for key in ("mergeGate", "suite") if key in row)])


def mark(flow, row, directory):
    """Name this attempt, and return the earlier ones it may build on and the tests to repeat because the machine was busy."""
    key, afresh = flow.record(row["id"])["key"], flow.start is not None and not flow.again
    write_json(directory / "identity.json", dict(key=key, afresh=afresh))
    earlier = [] if afresh else list(flow.attempt_before(directory, key))
    last = earlier[0] if earlier else None
    found = last and kept(last / "items.json")
    if found and found["busy"]:
        write_json(directory / "first.json", dict(busy=found["busy"], place=last.relative_to(flow.root).as_posix(), load=flow.load_of(last)))
        return earlier, found
    if last and not found and (first := kept(last / "first.json")):  # The rerun itself was cut off.
        write_json(directory / "first.json", first)
    return earlier, None


def repeated(found):
    """Names of the tests to repeat; none when the step has to run as a whole."""
    return [row["id"] for row in found["busy"] + found["notRun"] if row["id"]] if found else []


def gate_command(flow, row, directory):
    argv = ["project", "merge-gate", "--project", flow.tree, "--config", places(flow, row), "--output", directory / "output"]
    if flow.request["take"] and row["id"] == flow.request["gates"][0]:
        argv += ["--take", flow.request["take"], "--message", flow.request["message"]]
        if flow.request["source"]:
            argv += ["--from", flow.request["source"]]
    return argv + (["--advance"] if row.get("advance") else [])


def gate_judge(flow, row, receipt, directory):
    data, found = data_of(receipt), acceptance_items.empty()
    if data is None:
        return Outcome("error", failure=receipt_failure(receipt, "MERGE_GATE_FAILED")), found
    if data["status"] == "blocked":
        return Outcome("blocked", failure=issue("MERGE_CONFLICT", "合并有冲突，停在工作目录里。解决、提交以后用 run-resume 继续：" + "、".join(data["conflicts"][:8]),
                                                details=data["conflicts"])), found
    found["passed"] = [dict(id=name, text="") for name in data["passed"]]
    found["failed"] = [dict(id=check["id"], text="；".join(check["reasons"])[:acceptance_items.TEXT]) for check in data["failed"]]
    outputs = dict(report=data["report"], branch=data["branch"], advanced=data["advanced"])
    follow_ups = []
    chain = flow.request["config"]
    if Path(chain).is_relative_to(flow.tree) and (not Path(chain).is_file() or sha(read(Path(chain))) != flow.request["configSha256"]):
        follow_ups.append(issue("CHAIN_CHANGED", "合进来的提交改了验收清单，这一轮仍按开始时的清单跑。看过改动以后，用新的输出目录重新开始。"))
    if data["failed"]:
        return Outcome("error", outputs=outputs, follow_ups=follow_ups, failure=issue(
            "CHECKS_FAILED", f"合并关卡有 {len(data['failed'])} 项没过，分支没有推进。", count=len(data["failed"]), details=data["failed"][:10])), found
    return Outcome("ok", outputs=outputs, follow_ups=follow_ups), found


def step_command(flow, row, directory):
    earlier, doubt = mark(flow, row, directory)
    argv = ["workflow", "acceptance-step", "--project", flow.tree, "--config", flow.root / CHAIN, "--step", row["id"], "--output", directory / "output"]
    if made := flow.made(row["id"]):
        argv += ["--product", made["path"]]
    if flow.busy or flow.again:
        argv += ["--busy"]
    segments = flow.segments(row["id"])
    if wanted := segments or row.get("segments"):
        again = repeated(doubt)
        if again and set(again) <= set(wanted):
            segments = again
            write_json(directory / "earlier.json", {key: [test for test in doubt[key] if test["id"] not in again] for key in ("passed", "failed")})
        elif passed := passed_lines(row, wanted, earlier):
            write_json(directory / "earlier.json", dict(passed=[dict(id=name, text=f"passed in {place}") for name, place in passed.items()], failed=[]))
            segments = [name for name in wanted if name not in passed] or wanted[-1:]
    return argv + [word for name in segments for word in ("--segment", name)]


def passed_lines(row, wanted, earlier):
    """Segments that an attempt which was killed had already printed as passed."""
    found = {}
    if "passed" not in row.get("results", {}):
        return found
    for folder in earlier:
        if (folder / "output/step.json").is_file():
            continue  # It came to its end; a repetition is meant to repeat all of it.
        log = folder / "output" / f"{row['id']}.log"
        said = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
        done = {test["id"] for test in acceptance_items.lines(row["results"], said)["passed"]}
        past = (kept(folder / "earlier.json") or dict(passed=[]))["passed"]
        found.update({name: folder.name for name in wanted if name in done or name in {test["id"] for test in past}})
        break
    return found


def step_judge(flow, row, receipt, directory):
    data = data_of(receipt)
    if data is None:
        return Outcome("error", failure=receipt_failure(receipt, "STEP_NOT_RUN")), acceptance_items.empty()
    found = data.get("items") or acceptance_items.empty()
    have = {test["id"] for test in found["passed"] + found["failed"]}
    earlier = kept(directory / "earlier.json") or acceptance_items.empty()
    found["passed"] += [test for test in earlier["passed"] if test["id"] not in have]
    old = [dict(test, old=True) for test in earlier["failed"] if test["id"] not in have]
    found["failed"] += old
    outputs, follow_ups = dict(report=data["report"], log=data["log"]), []
    if made := data.get("product"):
        outputs.update(product=made["path"], productSha256=made["sha256"], productBytes=made["bytes"])
        if not made["fresh"]:
            follow_ups.append(issue("PRODUCT_OLD", f"{row['id']} 跑完了，但没有改动 {row['product']}，用的还是以前留下的那一份。"))
    if (used := flow.made(row["id"])) and digest_of(used["path"]) != used["sha256"]:
        follow_ups.append(issue("PRODUCT_TOUCHED", f"{row['id']} 运行时改了前面做好的 {used['path']}，之后测的已经不是打出来的那一份，"
                                "接着跑也会重新打包。把改动挪到做它的那一步。"))
    if data["status"] == "ok" and not old:
        return Outcome("ok", outputs=outputs, follow_ups=follow_ups), found
    return Outcome("error", outputs=outputs, follow_ups=follow_ups, failure=issue(
        "STEP_FAILED", ("；".join(data["reasons"]) or f"重跑的都过了，另有 {len(old)} 条上一次就没过")[:600] + f"。完整输出：{data['log']}", details=data["lastLines"][-12:])), found


def suite_command(flow, row, directory):
    made = flow.made(row["id"])
    document, _ = suite_document(Path(places(flow, row)), made and made["path"])
    (directory / "suite.json").write_bytes(encoded(document))
    argv = ["qa", "progression-suite", "--manifest", directory / "suite.json", "--output", directory / "output"]
    if flow.busy or flow.again:
        argv += ["--workers", "1"]
    wanted, tags = flow.segments(row["id"]), row.get("tags", [])
    earlier, doubt = mark(flow, row, directory)
    if again := repeated(doubt):
        return [*argv, "--baseline", earlier[0] / "output/results.json", "--only", *again]
    for folder in earlier:
        path = next((path for path in (folder / "output/results.json", folder / "output/unfinished.json") if path.is_file()), None)
        if path is None:
            continue
        passed = {case["id"] for case in load(read(path, max_bytes=RECEIPT_BYTES))["cases"] if case["status"] == "passed"}
        chosen = [case["id"] for case in document["cases"] if (not wanted or case["id"] in wanted) and (not tags or set(tags) & set(case.get("tags", ())))]
        if passed & set(chosen):
            argv += ["--baseline", path]
            wanted, tags = [name for name in chosen if name not in passed] or chosen[-1:], []
        break
    if wanted:
        argv += ["--only", *wanted]
    return argv + [word for tag in tags for word in ("--tag", tag)]


def suite_judge(flow, row, receipt, directory):
    data, found = data_of(receipt), acceptance_items.empty()
    if data is None or not Path(data.get("report") or "-").is_file():
        return Outcome("error", failure=receipt_failure(receipt, "SUITE_NOT_RUN")), found
    document = load(read(Path(data["report"]), max_bytes=RECEIPT_BYTES))
    if any(cut_off(case) for case in document["cases"]):  # No answer yet: the next attempt keeps what had passed.
        return Outcome("error", failure=issue("SUITE_STOPPED", "验收跑到一半被停下，没跑完的段不算没过。用 run-resume 接着跑。")), found
    flaky = []
    for case in document["cases"]:
        kind = case.get("classification") or {}
        test = dict(id=case["id"], text="" if case["status"] == "passed" else first_failure((case.get("reruns") or [case])[0]) or case["status"])
        if case["status"] == "passed":
            found["passed"].append(test)
        elif not case.get("runDir"):
            found["notRun"].append(test)
        else:
            ended = case.get("finishedAt")
            when = dict(old=True) if case["source"]["kind"] == "baseline" else dict(window=[ended - case["durationSeconds"], ended]) if ended else {}
            found["failed"].append(dict(test, **when))
        flaky += [case["id"]] if kind.get("class") == "flaky" else []
    outputs = dict(report=data["report"], summary=data["summary"], reportSha256=acceptance_tree.digest(Path(data["report"])), omitted=len(document["omitted"]))
    follow_ups = [issue("SUITE_FLAKY", "先没过、重跑才过：" + "、".join(flaky[:20]), count=len(flaky))] if flaky else []
    if (made := flow.made(row["id"])) and digest_of(made["path"]) != made["sha256"]:
        return Outcome("error", outputs=outputs, follow_ups=follow_ups, failure=issue(
            "PRODUCT_CHANGED", f"验收的时候包被换了，这份结果不算数：{made['path']}")), found
    if not found["passed"] and not found["failed"]:
        return Outcome("error", outputs=outputs, failure=issue("SUITE_NOT_CHECKED", "一段也没有跑。")), found
    if missed := len(found["failed"]) + len(found["notRun"]):
        return Outcome("error", outputs=outputs, follow_ups=follow_ups, failure=issue(
            "SUITE_FAILED", f"{len(found['failed'])} 段没过，{len(found['notRun'])} 段没跑成。逐段原因：{data['summary']}", count=missed)), found
    return Outcome("ok", outputs=outputs, follow_ups=follow_ups), found


KINDS = {"mergeGate": (gate_command, gate_judge), "command": (step_command, step_judge), "suite": (suite_command, suite_judge)}


def doubt(flow, row, directory, outcome, found, broken):
    """Set apart what failed while the machine was too busy: it neither passed nor really failed."""
    marks = [(test.pop("old", False), test.pop("window", (None, None)), test) for test in found["failed"]]
    if "mergeGate" in row or broken or outcome.status != "error":
        return
    found["busy"] = [test for old, window, test in marks if not old and flow.doubtful(directory, *window)]
    found["failed"] = [test for _, _, test in marks if test not in found["busy"]]
    if not marks and flow.doubtful(directory):  # It broke as a whole, for example by running out of time.
        found["busy"] = [dict(id="", text=outcome.failure["message"][:acceptance_items.TEXT])]
    if found["busy"]:
        outcome.failure["message"] = f"机器忙的时候有 {len(found['busy'])} 条没过，不算真失败。" + outcome.failure["message"]


def judged(row, judge):
    """Every step is held to the same rules: it leaves the commit and the files of others alone, and its tests are kept."""

    def decide(receipt, flow, directory):
        before = flow.record(row["id"])["inputs"].get("commit")
        outcome, found = judge(flow, row, receipt, directory)
        now, others = acceptance_tree.head(flow.tree), acceptance_tree.changes(flow.tree, flow.generated)[1]
        broken = None
        if outcome.status != "blocked":  # An open merge is for a person to finish.
            if before and now != before:
                broken = issue("COMMIT_CHANGED", f"{row['id']} 运行的时候，工作目录换到了别的提交，这一步的结果不算数。")
            elif others:
                broken = issue("TREE_CHANGED", f"{row['id']} 运行以后，工作目录多了没提交的改动：" + "、".join(others[:8])
                               + "。是它该写的就加进清单的 generated。", count=len(others), details=others[:SHOWN])
        doubt(flow, row, directory, outcome, found, broken)
        if broken:
            outcome.status, outcome.failure = "error", broken
        elif outcome.status == "error" and row.get("onFailure", "go-on" if "suite" in row else "stop") == "go-on" and outcome.outputs:
            outcome.status = "partial"
        acceptance_tree.leave(flow.tree, flow.generated, directory / "left")
        write_json(directory / "items.json", found)
        if first := kept(directory / "first.json"):
            outcome.outputs["first"] = first
        outcome.outputs.update(busy=len(found["busy"]), commit=now, items=str(directory / "items.json"), itemsSha256=acceptance_tree.digest(directory / "items.json"))
        return outcome

    return decide


def inputs_of(row):
    def inputs(flow):
        if "mergeGate" in row:
            return dict(step=row, take=flow.request["take"], source=flow.request["source"])
        made = flow.made(row["id"])
        known = dict(step=row, commit=acceptance_tree.head(flow.tree), segments=flow.segments(row["id"]), product=made and made["sha256"])
        if "suite" in row:
            with contextlib.suppress(OSError, ValueError):
                known["suiteSha256"] = suite_document(Path(places(flow, row)), made and made["path"])[1]
        return known

    return inputs


def suites(flow):
    return [flow.outputs(row["id"]) for row in flow.request["chain"]["steps"] if "suite" in row and "report" in flow.outputs(row["id"])]


def report_command(flow, directory):
    argv = ["qa", "report", *(word for row in suites(flow) for word in ("--input", row["report"])), "--output", directory / "output"]
    for folder in flow.request["previous"] if not flow.request["segments"] else ():
        # qa report compares coverage by the order of its inputs, so only a run with the same suites, all of them, will do.
        request, last = (kept(Path(folder) / "flow.json") or {}).get("request", {}), Path(folder) / "steps" / directory.parent.name
        places = sorted(last.glob("attempt-*/output/report.json"), key=lambda path: path.stat().st_mtime)
        if places and not request.get("segments") and [row["id"] for row in request["chain"]["steps"]] == [row["id"] for row in flow.request["chain"]["steps"]]:
            return [*argv, "--previous", places[-1]]
    return argv


def report_judge(receipt, flow, directory):
    data = data_of(receipt)
    if data is None or "markdown" not in data:
        return Outcome("error", failure=receipt_failure(receipt, "REPORT_FAILED"))
    return Outcome("ok", outputs=dict(report=data["report"], markdown=data["markdown"], commit=acceptance_tree.head(flow.tree)))


def steps(document):
    rows = []
    for row in document["request"]["chain"]["steps"]:
        command, judge = KINDS[next(key for key in KINDS if key in row)]
        rows.append(Step(row["id"], lambda flow, directory, row=row, command=command: command(flow, row, directory), judged(row, judge),
                         inputs=inputs_of(row), verify=lambda outputs: {outputs["items"]: outputs["itemsSha256"]}))
    if any("suite" in row for row in document["request"]["chain"]["steps"]):
        rows.append(Step(REPORT_STEP, report_command, report_judge, inputs=lambda flow: dict(suites=[row["reportSha256"] for row in suites(flow)])))
    return rows


# -- command -----------------------------------------------------------------------------------------------------


def chosen_segments(words, rows):
    """--segment NAME, or STEP=NAME when more than one step can be limited."""
    able = {row["id"]: row for row in rows if "suite" in row or SEGMENTS in row.get("command", ())}
    found = {}
    for word in words:
        step, sign, name = word.partition("=")
        if not sign or step not in able:
            step, name = next(iter(able)) if len(able) == 1 else None, word
        if step is None:
            fail("ACCEPTANCE_SEGMENT", word, "写成“步骤=段名”，能只跑几段的步骤有：" + ("、".join(able) or "没有"))
        known = able[step].get("segments")
        if not name or known and name not in known:
            fail("ACCEPTANCE_SEGMENT", word, f"{step} 里没有这一段")
        found.setdefault(step, []).append(name)
    return {step: list(dict.fromkeys(names)) for step, names in found.items()}


def prepare(args, output):
    tree = Path(git(safe(args.project), "rev-parse", "--show-toplevel")).resolve()
    if output == tree or output.is_relative_to(tree) or tree.is_relative_to(output):
        fail("FLOW_OUTPUT_OVERLAP", output, "输出目录不能和工作目录重叠，请放到它外面。")
    if output.exists():
        fail("FLOW_OUTPUT_EXISTS", output, "输出目录已存在。继续上次的流程用 run-resume，重新开始请换一个新目录。")
    config = safe(args.config)
    chain = configuration(config)
    gates = [row["id"] for row in chain["steps"] if "mergeGate" in row]
    if args.take and not (gates and args.message):
        fail("CLI_USAGE", "--take", "--take 要有 --message，清单里还要有 mergeGate 步骤。")
    if (args.source or args.message) and not args.take:
        fail("CLI_USAGE", "--from", "--from 和 --message 只和 --take 一起用。")
    commit = acceptance_tree.head(tree)
    source = args.source
    if source and Path(source).expanduser().exists():
        source = str(Path(source).expanduser().resolve())
    previous = acceptance_report.earlier_runs(output, str(tree), NAME)
    if args.previous:
        previous = [] if args.previous == "none" else [str(Path(args.previous).expanduser().resolve())]
        if previous and not (Path(previous[0]) / "flow.json").is_file():
            fail("ACCEPTANCE_PREVIOUS", args.previous, "这不是一轮验收的输出目录。")
    inferred = [dict(name="工作目录", value=str(tree), basis="declared"), dict(name="清单", value=str(config), basis="declared"),
                dict(name="开始时的提交", value=commit, basis="evidence", evidence=["HEAD"])]
    if args.take:
        inferred.append(dict(name="合入", value=args.take, basis="declared"))
    return dict(flow=NAME, source=dict(stateSha256=sha(commit.encode())), inferred=inferred, notVerified=NOT_VERIFIED, request=dict(
        tree=str(tree), config=str(config), configSha256=sha(read(config)), chain=chain, gates=gates, take=args.take, source=source, previous=previous,
        waiting=[row["id"] for row in chain["steps"] if "mergeGate" not in row],
        message=args.message, segments=chosen_segments(args.segment, chain["steps"])))


def planned(document):
    """What each step will run. Values that only an earlier step can produce are left out."""
    rows = []
    for row in document["request"]["chain"]["steps"]:
        command = row.get("command") or (["grea", "project", "merge-gate", "--config", row["mergeGate"]] if "mergeGate" in row
                                         else ["grea", "qa", "progression-suite", "--manifest", row["suite"]])
        rows.append(dict(id=row["id"], status="planned", attempts=0, command=command))
    if any("suite" in row for row in document["request"]["chain"]["steps"]):
        rows.append(dict(id=REPORT_STEP, status="planned", attempts=0, command=["grea", "qa", "report"]))
    return rows


def run(args):
    output = Path(args.output).expanduser().absolute()
    output = output.parent.resolve() / output.name
    document = prepare(args, output)
    if args.dry_run:
        return dict(contract=REPORT, flow=NAME, status="ok", greaVersion=__version__, run=str(output), dryRun=True,
                    product=dict(complete=False, path=None), inferred=document["inferred"], steps=planned(document),
                    followUps=[], notVerified=document["notVerified"], next=None), EXIT["ok"]
    flow = Acceptance.create(output, document, steps(document))
    write_json(output / CHAIN, document["request"]["chain"])
    if args.detach:
        return launch(flow), EXIT["ok"]
    return flow.run()
