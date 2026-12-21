# 9. Update without a new package

English | [简体中文](../../教程/09-更新内容.md)

Your game is out, and you find a typing error or a level that is too hard. Building, review and waiting for players to update takes days. In this chapter the package stays and only its content changes: first for 5% of the players, then for everybody, and back again at once if something is wrong.

![The same package before the update, after it, and after taking it back; look at the text on the large button](../../images/tutorial/update.jpg)

Pictures, sounds, texts, tables and windows can be replaced. Code cannot; that needs a new package.

## 1. Set up a content store

The content store is an ordinary folder with all versions. First put the content of the package into it, as the first version, for all players:

```sh
uv run grea build content-publish --store outputs/ferry-content --build outputs/ferry-apk --source outputs/ferry-apk/workspace/Bundles/Android/Ferry/1.0.0 --version 1.0.0
uv run grea build content-rollout --store outputs/ferry-content --platform android --channel stable --version 1.0.0 --percent 100
```

Then let the game reach it. For a release use a CDN or any server for static files. On your own computer one command is enough; leave it running:

```sh
python3 -m http.server 8124 --directory outputs/ferry-content
```

On the phone, `127.0.0.1` is the phone itself, so its port has to lead to the computer:

```sh
adb reverse tcp:8124 tcp:8124
```

The address of the server is in `Assets/Game/Editor/Updates/updates.json` and is fixed when the package is built. The default is port 8124 of this computer. Before a release, change it to your own `https` address.

Now install the game and look at it. In Chinese the large button says 出航, in English "Set sail":

```sh
adb install outputs/ferry-apk/player/game.apk
```

## 2. Change the content

Change two files in `outputs/my-ferry`:

- `Assets/Game/Content/Labels/zh.json`: change `"home.sail"` from 出航 to 启航. If your phone is set to English, change the text in `en.json` instead;
- `Assets/Game/Editor/Updates/updates.json`: change `version` to `1.0.1`.

Open the project in Unity, switch to Android in Build Profiles and choose **Ferry > Build content for download**. The new content is in `outputs/my-ferry/Bundles/Android/Ferry/1.0.1`.

## 3. Give it to a few players

```sh
uv run grea build content-publish --store outputs/ferry-content --build outputs/ferry-apk --source outputs/my-ferry/Bundles/Android/Ferry/1.0.1 --project outputs/my-ferry --version 1.0.1
uv run grea build content-rollout --store outputs/ferry-content --platform android --channel stable --version 1.0.1 --percent 5
```

The result of publishing contains `newBytes`: of 20 MB of content only 23 KB are new, and that is all a player downloads.

Open the game again. You will probably still see the old text, because your chance of being chosen is only 5%. The choice depends on a number of the installation, so a device always gets the same answer. It does not show the new version today and the old one tomorrow.

## 4. Give it to everybody

Watch for a while. If nothing is wrong, go to 100%:

```sh
uv run grea build content-rollout --store outputs/ferry-content --platform android --channel stable --version 1.0.1 --percent 100
```

Open the game again, and the button has the new text. The package is still the same.

## 5. Take it back

Suppose that players report a problem:

```sh
uv run grea build content-rollback --store outputs/ferry-content --platform android --channel stable --reason "typo on the main screen"
```

Open it once more, and the old text is back. A version that was taken back cannot be released again; use a new number such as `1.0.2` after the correction. When you and a colleague talk about a version, you always mean the same content.

## Safety nets

- **Different code cannot be published.** If the code of the project differs from the released package, publishing stops and names the file, because the new content might use a script that the old package does not have. Think about what goes first: content or package.
- **Broken content goes back by itself.** If new content fails to start the game three times in a row, the fourth start uses the last version that worked.
- **It works without a network.** At the start the game waits three seconds at most. Without a network, or when a download breaks off, it uses the content it has.

## Done

You changed numbers, added a window, made progress safe, had the computer press the buttons, built a package, and updated it without a new one. The same steps work for a project of your own:

- to start a new project with GREA's framework, see [its description](../../../tools/unity/framework/packages/com.grea.framework/README.md) (Chinese);
- to turn an old game into a Unity project, see the [user guide](../guide.md);
- to know the reasons behind it, see the [topics](../topics/README.md).

All commands and options are in [Update the assets of a released game](../guide.md#update-the-assets-of-a-released-game).
