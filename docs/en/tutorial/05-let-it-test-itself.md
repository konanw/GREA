# 5. Let it test itself

English | [简体中文](../../教程/05-让它自己测自己.md)

The tests of the last chapter only check the rule. Whether the button is connected, the window opens and everything is right after a restart still needs somebody to press things. In this chapter the computer does the pressing: it starts the game in the background, presses buttons, reads texts, checks the save and takes pictures. It does not use your mouse, and no window appears.

Background tests work on macOS only.

## Write the steps

Create `Tools/QA/scenarios/journal.json`, which is outside `Assets`:

```json
{
  "id": "journal",
  "phase": "operate",
  "startupWait": 40,
  "steps": [
    {"root": "PrivacyWindow", "label": "同意隐私说明", "click": "AgreeButton", "waitClosed": true},
    {"root": "HomeWindow", "label": "主界面多了一个按钮", "visible": ["JournalButton"], "captureViewport": true},
    {"root": "HomeWindow", "label": "打开航海日志", "click": "JournalButton", "observe": "JournalWindow", "text": ["出航 0 次", "收下登船礼"], "player": {"coins": 200}, "captureViewport": true},
    {"root": "JournalWindow", "label": "收下登船礼", "click": "OkButton", "text": ["关闭"], "player": {"coins": 300}, "captureViewport": true},
    {"root": "JournalWindow", "label": "关闭", "click": "OkButton", "waitClosed": true}
  ]
}
```

Each step is a sentence: in which window (`root`), what to press (`click`), and what should be there afterwards. `observe` is the window that should open, `text` is what it should say, `player` checks a number of the account, and `captureViewport` takes a picture. `label` is a note for people; these say "agree", "open the journal", "take the gift" and "close". The test runs in Chinese on a Chinese system, so on another system write the English texts, such as `"Take the gift"`.

Write another one for after the restart, `Tools/QA/scenarios/journal-restart.json`:

```json
{
  "id": "journal-restart",
  "phase": "operate",
  "startupWait": 40,
  "steps": [
    {"root": "HomeWindow", "label": "重新启动后，礼物不能再领", "click": "JournalButton", "observe": "JournalWindow", "text": ["关闭"], "player": {"coins": 300}, "captureViewport": true}
  ]
}
```

First check that they are written correctly. This does not start the game:

```sh
uv run grea qa steps-check --scenarios outputs/my-ferry/Tools/QA/scenarios/journal.json --extension outputs/my-ferry/Tools/QA/steps-extension.json
```

`status` should be `ok`. If you type `clik` instead of `click`, it tells you in which step. `steps-extension.json` declares what this game adds to the format, such as `player`.

## Write the suite

The suite says which cases there are, which save each begins with and what the save should contain at the end. Create `Tools/QA/journal-suite.json`:

```json
{
  "schemaVersion": 1,
  "contract": "grea-qa-progression-suite/1",
  "profiles": {"local": "."},
  "runner": {
    "app": "/Player.app",
    "save": {"file": "Library/Application Support/org.grea.samples.fireflyferry/save/player/save.v1", "format": "grea-save"},
    "player": {"scenarioEnv": "GREA_STEPS_SCENARIO", "timeoutSeconds": 300},
    "env": {"GREA_STEPS_CAPTURE_DIR": "{run}/captures", "GREA_STEPS_RESULT": "{run}/steps.json"}
  },
  "cases": [
    {
      "id": "journal", "profile": "local", "seed": "fresh", "scenario": "scenarios/journal.json",
      "ledger": [{"path": "welcomed", "equals": true}, {"path": "coins", "equals": 300}],
      "cold": {"scenario": "scenarios/journal-restart.json"}
    }
  ]
}
```

`fresh` begins with an empty save, and `cold` closes the game and opens it again. Paths are relative to the folder of this file. Leave `/Player.app` as it is; the next command puts the new game there.

## Run it

```sh
uv run grea workflow to-player --project outputs/my-ferry --output outputs/my-player --define FERRY_QA --prepare-method Ferry.EditorTools.FerryContentBuild.App --suite outputs/my-ferry/Tools/QA/journal-suite.json
```

It copies the project, builds a game that runs in the background, checks that it starts and runs the suite. Here that took about three minutes, 40 seconds of them for the build. Look at `status` at the end: `ok` means that everything passed. `outputs/my-player/report.md` is the report for people.

This game needs two of the options: `FERRY_QA` compiles the test code, and `--prepare-method` packs the content first. Leave the second one out if you made the project without `--online`.

![Pictures from the background test: before, after, and after a restart](../../images/tutorial/journal-test.jpg)

The pictures are below `outputs/my-player/steps/06-suite`. Look at them even when the test passed. No check tells you that a text touches the frame or a colour is wrong.

## When it fails

Change `300` to `400` in the suite and run it again. It fails, and says which case, which value and what was found. After a change of the project use a new `--output`. If it was only interrupted, go on with `uv run grea workflow run-resume --run outputs/my-player`.

## Let it play the whole game

The repository has a test that plays from an empty account to level ten. It chooses boons, buys upgrades and tries again after a defeat:

```sh
uv run python examples/firefly-ferry/acceptance.py --output outputs/ferry-acceptance --only single
```

Battles run at ten times normal speed. Run it after a larger change, and you know whether there is a place where the game cannot go on. It tests the original in the repository; for your own project, take its `suite` function as a model.

All ways to write a step are in [the step runner](../../../plugin/skills/grea-test/references/游戏内步骤执行器.md) (Chinese); more uses are in [Test a game automatically](../guide.md#test-a-game-automatically).

Next: [Sell something](06-sell-something.md).
