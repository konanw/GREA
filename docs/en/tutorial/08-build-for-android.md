# 8. Build for Android

English | [简体中文](../../教程/08-出安卓包.md)

In this chapter the project becomes an APK that you can install. You find out how large it is and check that it starts on a device.

Unity 6000.7.1f1 needs its Android module, with SDK, NDK and OpenJDK; tick them in Unity Hub. Close Unity first: the project must not be open while it is built.

## Build

```sh
uv run grea build release-build --project outputs/my-ferry --platform android --app-version 1.0.0 --build-number 1 --output outputs/ferry-apk
```

The first time took about three minutes here, most of it turning C# into machine code for phones. The first build also downloads what Gradle needs. The result is in `outputs/ferry-apk`:

- `player/game.apk`: the package;
- `symbols/`: what you need to turn the addresses of a crash into function names. **Keep it for every version you release**;
- `release-manifest.json`: which sources went into the package, and checksums, so that you can later find out which version a player has.

It builds a copy of the project and does not switch your editor to Android.

The two numbers differ: `--app-version` is for people, and `--build-number` is what stores and updates compare. It must grow with every release.

## How large it is

```sh
uv run grea build release-size --build outputs/ferry-apk
```

With the journal this package has 48 MB, below the 100 MB that Google Play allows for an APK. `largest` in the result lists the files by size. The two largest are the code of the game and the Unity engine, with about ten megabytes each; pictures and music come after them. So if you want a smaller package, look at code and engine modules first and at pictures second.

Your own limit is in `Release/release.json` of the project. The sample sets 60 MB, and more than that is reported.

## Start it on a device

Connect a phone with USB debugging or start an emulator. `adb devices` shows its name, which goes into the command:

```sh
uv run grea build release-smoke --build outputs/ferry-apk --device emulator-5554
```

It installs and starts the game, takes two pictures, looks for crashes and removes the game again. If a game with the same package name is already on the device it stops, so no player's progress is touched.

`passed` only means that the game starts and the screen is not black. Whether it is fun, runs smoothly or works on other phones is something you find out by playing on real ones.

## What a release leaves out

A release has no test channel, and therefore no products for money and no advertisement buttons. Nor does it have the test code of chapter 5. For a store you also need your own signature and an AAB (add `--package aab`); see [Signing and channel packages](../guide.md#signing-and-channel-packages).

The package name is still the sample's `org.grea.samples.fireflyferry`. For a game of your own, change it in `Release/release.json` first.

Next: [Update content](09-update-content.md).
