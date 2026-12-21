# Testing a game without touching your mouse

English | [简体中文](../../专题/不占用鼠标的自动测试.md)

Playing through the whole game after every change is the most reliable test, and the one nobody wants to do. You can let the computer click. The usual way is a script that moves the system's mouse. It works, but it has two faults: the computer cannot be used for anything else meanwhile, and as soon as the window moves, every coordinate is wrong.

This topic describes another way. The game runs in the background without a window, the clicks happen inside the game, and you go on using your computer. The example is Firefly Ferry, the sample game in this repository.

![Pictures left by a background test: eight windows from one run](../../images/topics/background-captures.jpg)

## Three ways to click

| Way | Advantage | What it misses |
| --- | --- | --- |
| Call the function behind the button | Fastest, needs no picture | Whether the button is connected, covered or can be pressed at all |
| Move the system's mouse | Closest to a person | Occupies the computer, depends on the window's position, stops working when the screen is locked |
| A virtual pointer inside the game | Leaves the computer alone; several games can run at once | The part between the operating system and the game |

For the third way it matters where you step in. In every frame Unity's uGUI asks an "input source" where the pointer is and whether it is pressed. A test replaces this source, and everything after it stays as it is: the engine itself finds out what is under the pointer, whether press and release hit the same button, and then triggers the click.

One example shows the difference from calling the function. When a new account enters the game for the first time, the privacy notice covers the main screen. Let the test press the dock button below it, and this is the answer:

```text
blocked step=1 root=HomeWindow click=DockButton detail=front=/Canvas/Windows/PrivacyWindow_0_LOADING_InstanceModal
```

After `front=` stands the window that is in the way. Had the test called the function of the button, the dock would have opened and the test would have passed, although no person could press it. In converted interfaces an invisible full-screen picture that covers the buttons is a common fault, and only a real click finds it.

## No window, but a picture

Running in the background does not mean that there is no picture. The game uses the graphics card as always. It only draws into an image of a given size instead of a window, and that image is saved when needed.

There is one trap. On macOS a Unity game that is started in the background always has a screen of 640×480, whatever you ask for. A portrait game is then laid out for landscape, its buttons are squeezed together, and every fault you find is a false one. So the game has to believe that its screen has 750×1334 pixels, and picture, layout and clicks all have to use this size. GREA does this in a copy of the test build; the release build is not touched.

## Steps that do not break easily

The largest cost of automatic tests is not writing them but keeping them alive. Tests that fail whenever the interface moves a little are soon ignored. These rules come from experience.

**Find things by name, not by position.** The button is called `SailButton` wherever it is moved.

```json
{"root": "HomeWindow", "label": "签到窗口", "click": "SigninButton",
 "observe": "SigninWindow", "visible": ["TakeButton"], "captureViewport": true}
```

This step says: press the sign-in button on the main screen; the sign-in window should open and show a button for the reward; take a picture. The `label` is free text, here "the sign-in window".

**Wait for a result, not for a time.** Do not write "wait two seconds, then press". Write what should be seen. Until it is there, the test keeps waiting, and only a time limit makes it fail. A slow computer seldom raises a false alarm, and a fast one wastes no time.

**Say in every step what should happen.** A test that only presses can take a wrong turn, walk on to the end, and fail far away from the cause.

**Start every case from its own save.** When cases share a save and one fails, all later ones fail too. The cases of Firefly Ferry start from an empty save or from a given one, each in a folder of its own. That is also why several can run at once.

**Check the steps before running them.** If `click` is misspelled as `clik`, it is too slow to find out after the game has started and pressed twenty buttons. Check the spelling first; it takes seconds:

```sh
uv run grea qa steps-check --scenarios examples/firefly-ferry/Project/Tools/QA/scenarios/first-steps.json --extension examples/firefly-ferry/Project/Tools/QA/steps-extension.json
```

## How deep to check

"The screen shows 400 coins" does not mean that the account has 400. There are four layers, from the surface down:

| Layer | Question | Example |
| --- | --- | --- |
| Screen | Is there what should be seen? | The window opened, the text is right |
| Account | Did the number really change? | The sign-in raised the coins from 200 to 400 |
| Save | Did it reach the disk? | After the end, the lamp in the save file has level 1 |
| Restart | Is it still there? | Close the game, open it, and the progress is the same |

The deeper the layer, the worse the faults it finds, and the fewer people test it. The last one deserves the time: a change that was made in memory but never saved is invisible to the first two.

Here are two deliberate mistakes, to see what a failure says. The first expects "每周签到" (weekly sign-in) instead of "七日签到" (seven-day sign-in), the second expects 500 coins after signing in:

```text
assertion step=1 label=打开签到 missing=每周签到 actual=七日签到|第 1 天|×200|第 2 天|×6|…
assertion step=2 label=签到 coins=400
```

A good message tells you what is wrong without another run: which step, what was expected, and what was there.

## Let every step look around

Some faults never get a step of their own, although they can appear anywhere. Turn them into checks that run in every step: write them once and they cover every window. Firefly Ferry looks for two:

- **Text that is cut off.** When a text does not fit, its end disappears without an error. This happens most often after switching to English.
- **Exceptions in the log.** A game that did not crash may still have failed. An exception during the run fails the case, even if every step went through.

## Tests that find their own way

Fixed steps are good for checking windows, not for playing the whole game. Every battle offers different boons, and after a defeat you have to upgrade first. For this you do not write steps but rules:

- When three boons are offered, take the most suitable one.
- When the result is shown, go back to the main screen.
- When an unknown window appears, look for its close button.
- When nothing has moved for a while, stop, take a picture and report where it is stuck.

The last one matters most. Only a test that can tell "I am stuck" can be left alone overnight.

This is how Firefly Ferry is played from an empty account to level ten, with battles at ten times their speed. It took 16 battles, with upgrades of the lamp and the crew in between, and a little over four minutes.

## Tests that fail sometimes

A test that fails now and then is worse than none, because everybody learns to ignore it. Run the same case again to find out which kind it is:

- **It fails every time**: something is broken.
- **It fails sometimes**: usually the test presses too early, but the game may really have a problem with the order of events. The second kind is often valuable. Do not cover it up with "wait a few more seconds".

A tool can repeat the case (`--rerun`), but the result has to say that it only passed when repeated. It must not disappear among those that passed.

We ran the 30 steps through the main windows of Firefly Ferry ten times in a row in the background. All ten passed, about half a minute each. That does not prove that it will never fail by chance, but until a test gets this far it does not belong on the list that runs every day.

## Run it yourself

You need macOS and Unity 6000.7.1f1. The first command makes the project with the test code, the second builds and runs it:

```sh
uv run python examples/firefly-ferry/create.py --output outputs/my-ferry --online --tests
uv run grea workflow to-player --project outputs/my-ferry --output outputs/my-player --define FERRY_QA --prepare-method Ferry.EditorTools.FerryContentBuild.App --suite examples/qa/ferry-suite.json
```

On an Apple M5 Pro that was busy with other work this took about seven and a half minutes. The 30 steps through the main windows took 28 seconds of it and left 17 pictures. Then the game was played to level ten and started again to check the save. The steps compare Chinese texts, so on a system in another language change them first, as the [tutorial](../tutorial/05-let-it-test-itself.md) explains. When it is done, read `outputs/my-player/report.md`, then look through the pictures under `steps/06-suite`.

## Trade-offs

- **The virtual pointer skips the operating system.** Conflicts with system gestures, a notch that covers a button, system dialogs: none of these are tested. It replaces "press everything after each change", not playing on a real phone before a release.
- **Ten times the speed saves time and also changes it.** How animations, countdowns and sounds fit together must be judged at normal speed.
- **A test cannot say whether it looks good.** Every check can pass while a button sits on a border. Somebody has to look at the pictures, or compare them with those of the last run.
- **Test code belongs in the test build, never in the release.** Here a compiler symbol separates the two, and the test build must not be published.

## What does not work

- Running in the background was only verified on macOS.
- Only uGUI is supported, and only with an input module that reads `BaseInput`, such as `StandaloneInputModule`. With the interface module of the new Input System it stops with an error; it does not pretend to pass.
- In the battles of Firefly Ferry the program steers the ferry and uses skills directly instead of pressing. How these two feel is not covered by the test.

## Read on

- Write a test from nothing: [Let it test itself](../tutorial/05-let-it-test-itself.md)
- Use it in your own project: [Test a game automatically](../guide.md#test-a-game-automatically)
- Everything a step can say: [the step runner](../../../plugin/skills/grea-test/references/游戏内步骤执行器.md) (Chinese)
- Simulate hundreds of battles without a picture: [Simulate many battles](../guide.md#simulate-many-battles)
