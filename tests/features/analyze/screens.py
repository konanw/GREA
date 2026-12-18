"""Self-made interface pictures and a short recording built from them, generated inside the tests.

Nothing here comes from a real game: every picture is drawn from rectangles, circles and bars, and the recording is
encoded from those pictures with ffmpeg on the spot.
"""

import shutil
import subprocess

from PIL import Image, ImageDraw

DESIGN = (375, 667)


def _bars(draw, x, y, widths, colour, height=10, gap=8):
    for i, width in enumerate(widths):
        draw.rounded_rectangle((x, y + i * (height + gap), x + width, y + i * (height + gap) + height), 4, fill=colour)


def home():
    image = Image.new("RGB", DESIGN, (38, 70, 140))
    draw = ImageDraw.Draw(image)
    for y in range(0, DESIGN[1], 4):
        draw.line((0, y, DESIGN[0], y), fill=(38, 70 + y // 12, 140 + y // 10))
    draw.rectangle((0, 0, DESIGN[0], 70), fill=(20, 30, 60))
    _bars(draw, 20, 25, [120], (240, 240, 240), 18)
    draw.ellipse((300, 15, 350, 65), fill=(250, 200, 40))
    for i, colour in enumerate(((230, 90, 60), (90, 200, 120), (240, 180, 50))):
        top = 360 + i * 90
        draw.rounded_rectangle((70, top, 305, top + 66), 22, fill=colour, outline=(255, 255, 255), width=3)
        _bars(draw, 130, top + 26, [110], (255, 255, 255), 14)
    draw.polygon([(187, 120), (280, 300), (94, 300)], fill=(250, 250, 250))
    return image


def shop(dot=0):
    image = Image.new("RGB", DESIGN, (40, 120, 80))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, DESIGN[0], 80), fill=(25, 70, 45))
    _bars(draw, 20, 30, [90, 60], (250, 250, 250), 12)
    for row in range(3):
        for column in range(2):
            left, top = 25 + column * 170, 110 + row * 170
            draw.rounded_rectangle((left, top, left + 155, top + 150), 14, fill=(245, 235, 210))
            draw.ellipse((left + 45, top + 20, left + 110, top + 85), fill=((60 * row + 80) % 255, 90, 180 - 40 * column))
            _bars(draw, left + 25, top + 105, [105], (120, 90, 60), 12)
    x = 40 + (dot * 9) % 280
    draw.ellipse((x, 640, x + 14, 654), fill=(255, 255, 255))
    return image


def popup():
    """Reward window: an RGBA picture, transparent outside the window, like a rendered window prefab."""
    image = Image.new("RGBA", DESIGN, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((45, 180, 330, 500), 20, fill=(255, 250, 240, 255), outline=(220, 120, 40, 255), width=4)
    draw.rounded_rectangle((45, 180, 330, 240), 20, fill=(230, 130, 40, 255))
    _bars(draw, 120, 202, [135], (255, 255, 255, 255), 16)
    draw.regular_polygon((187, 330, 60), 5, fill=(250, 200, 30, 255))
    draw.rounded_rectangle((95, 420, 280, 475), 18, fill=(70, 170, 90, 255))
    _bars(draw, 145, 440, [85], (255, 255, 255, 255), 14)
    return image


def distractors():
    """Other self-made windows that look nothing like the recorded ones but share colours and shapes."""
    pictures = []
    for i, (background, accent) in enumerate((((200, 60, 60), (250, 230, 230)), ((90, 90, 90), (30, 200, 200)),
                                               ((240, 240, 240), (40, 40, 160)), ((40, 70, 140), (240, 90, 60)),
                                               ((40, 120, 80), (250, 250, 250)))):
        image = Image.new("RGB", DESIGN, background)
        draw = ImageDraw.Draw(image)
        for j in range(4 + i):
            top = 60 + j * 120
            draw.rectangle((20 + 10 * i, top, 355 - 15 * j, top + 70), fill=accent)
            draw.ellipse((300 - 30 * i, top + 10, 350 - 30 * i, top + 60), fill=background)
        pictures.append(image)
    return pictures


def over(base, window, dim=0.5):
    """``window`` over ``base`` behind a dark veil, as a game shows a popup."""
    veiled = Image.blend(base, Image.new("RGB", base.size, (0, 0, 0)), dim)
    veiled.paste(window.convert("RGB"), (0, 0), window.getchannel("A"))
    return veiled


def timeline(fps=10):
    """Pictures of the recording and the expected scenes as (screen, start, end) in seconds."""
    a, c = home(), popup()
    frames = []
    frames += [a] * int(3 * fps)
    for i in range(int(0.5 * fps)):
        frames.append(Image.blend(a, shop(0), (i + 1) / (0.5 * fps + 1)))
    frames += [shop(i) for i in range(int(4 * fps))]
    frames += [over(shop(40), c)] * int(3 * fps)
    frames += [shop(40 + i) for i in range(int(1.5 * fps))]
    frames += [a] * int(2 * fps)
    expected = [("home", 0.0, 3.0), ("shop", 3.5, 7.5), ("popup", 7.5, 10.5), ("shop", 10.5, 12.0), ("home", 12.0, 14.0)]
    return frames, expected


def encode(frames, path, fps=10, size=(400, 760), codec="mpeg4"):
    """Encode RGB pictures as a recording of ``size``: the game area centred between black bars."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required")
    width, height = size
    area = (360, 640)
    left, top = (width - area[0]) // 2, (height - area[1]) // 2
    process = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                "-s", f"{width}x{height}", "-r", str(fps), "-i", "-", "-c:v", codec, "-q:v", "4",
                                "-pix_fmt", "yuv420p", "-y", str(path)], stdin=subprocess.PIPE)
    canvas = Image.new("RGB", size, (0, 0, 0))
    for frame in frames:
        canvas.paste(frame.resize(area, Image.Resampling.LANCZOS), (left, top))
        process.stdin.write(canvas.tobytes())
    process.stdin.close()
    if process.wait(timeout=120):
        raise RuntimeError("ffmpeg failed to encode the sample recording")
    return (left, top, left + area[0], top + area[1])


IMAGE_GUID, TEXT_GUID, BUTTON_GUID = "fe87c0e1cc204ed48ad3b37840f39efc", "5f7201a12d95ffc409449d95f23cf332", "4e29b1a8efbd4b44bb3f3716e73f07ff"


def _meta(path, guid):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_name(path.name + ".meta").write_text(f"fileFormatVersion: 2\nguid: {guid}\n", encoding="utf-8")


def _prefab(nodes, nested=()):
    """Prefab YAML text for nodes (name, parent index or None, size, components, sprite guid or None, text or None)."""
    parts = ["%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n"]
    for i, (name, parent, size, components, sprite, text) in enumerate(nodes):
        go, rect = 1000 + i * 10, 1001 + i * 10
        parts.append(f"--- !u!1 &{go}\nGameObject:\n  m_Name: {name}\n  m_IsActive: 1\n")
        father = 0 if parent is None else 1001 + parent * 10
        parts.append(f"--- !u!224 &{rect}\nRectTransform:\n  m_GameObject: {{fileID: {go}}}\n  m_Father: {{fileID: {father}}}\n"
                     f"  m_AnchorMin: {{x: 0.5, y: 0.5}}\n  m_AnchorMax: {{x: 0.5, y: 0.5}}\n"
                     f"  m_SizeDelta: {{x: {size[0]}, y: {size[1]}}}\n")
        for j, guid in enumerate(components):
            body = f"--- !u!114 &{1002 + i * 10 + j}\nMonoBehaviour:\n  m_GameObject: {{fileID: {go}}}\n" \
                   f"  m_Script: {{fileID: 11500000, guid: {guid}, type: 3}}\n"
            if guid == IMAGE_GUID:
                body += f"  m_Sprite: {{fileID: 21300000, guid: {sprite}, type: 3}}\n" if sprite else "  m_Sprite: {fileID: 0}\n"
            if guid == TEXT_GUID and text:
                body += f"  m_Text: {text}\n"
            parts.append(body)
    for k, guid in enumerate(nested):
        parts.append(f"--- !u!1001 &{9000 + k}\nPrefabInstance:\n  m_SourcePrefab: {{fileID: 100100000, guid: {guid}, type: 3}}\n")
    return "".join(parts)


def unity_project(root):
    """A small Unity project tree as text: a shop window with a buy tip, a bag window, a reward popup, a coin item
    nested twice and a non-UI Prefab."""
    root.mkdir()
    (root / "ProjectSettings").mkdir()
    cache = root / "Library/PackageCache/com.unity.ugui@0/Runtime/UI/Core"
    for name, guid in (("Image", IMAGE_GUID), ("Text", TEXT_GUID), ("Button", BUTTON_GUID)):
        path = cache / f"{name}.cs"
        _meta(path, guid)
        path.write_text("// stand-in\n", encoding="utf-8")
    ui = root / "Assets/UI"
    _meta(root / "Assets/Art/coin.png", "a" * 32)
    _meta(root / "Assets/Art/panel.png", "b" * 32)
    files = {
        "Shop/ShopWindow.prefab": ("c" * 32, [("ShopWindow", None, (720, 1280), [IMAGE_GUID], "b" * 32, None),
                                              ("Title", 0, (300, 60), [TEXT_GUID], None, "Shop"),
                                              ("Buy", 0, (200, 80), [IMAGE_GUID, BUTTON_GUID], "b" * 32, None),
                                              ("Close", 0, (60, 60), [IMAGE_GUID, BUTTON_GUID], None, None),
                                              ("Price", 0, (100, 40), [TEXT_GUID], None, "100"),
                                              ("Count", 0, (100, 40), [TEXT_GUID], None, "3")], ["d" * 32, "d" * 32]),
        "Reward/RewardPopup.prefab": ("e" * 32, [("RewardPopup", None, (500, 600), [IMAGE_GUID], "b" * 32, None),
                                                 ("Ok", 0, (200, 80), [IMAGE_GUID, BUTTON_GUID], "abcdef" * 5 + "ab", None),
                                                 ("Label", 0, (200, 40), [TEXT_GUID], None, '"You got it"')], []),
        "Item/CoinItem.prefab": ("d" * 32, [("CoinItem", None, (100, 100), [IMAGE_GUID], "a" * 32, None),
                                            ("Num", 0, (60, 30), [TEXT_GUID], None, "9")], []),
        "Shop/Item/BuyTip.prefab": ("3" * 32, [("BuyTip", None, (720, 1280), [IMAGE_GUID], None, None),
                                               ("Ok", 0, (200, 80), [IMAGE_GUID, BUTTON_GUID], None, None),
                                               ("Text", 0, (300, 40), [TEXT_GUID], None, "Buy?")], []),
        "Bag/BagView.prefab": ("4" * 32, [("BagView", None, (720, 1280), [IMAGE_GUID], "b" * 32, None)]
                                         + [(f"Slot{i}", 0, (100, 100), [IMAGE_GUID], None, None) for i in range(5)], []),
    }
    for name, (guid, nodes, nested) in files.items():
        path = ui / name
        _meta(path, guid)
        path.write_text(_prefab(nodes, nested), encoding="utf-8")
    bar = ui / "Menu/MenuBar.prefab"
    _meta(bar, "5" * 32)
    bar.write_text(_prefab([("MenuBar", None, (720, 1280), [IMAGE_GUID], None, None)]
                           + [(f"Tab{i}", 0, (120, 120), [IMAGE_GUID, BUTTON_GUID], None, None) for i in range(5)]), encoding="utf-8")
    plain = root / "Assets/World/Tree.prefab"
    _meta(plain, "f" * 32)
    plain.write_text("%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Name: Tree\n--- !u!4 &2\nTransform:\n  m_GameObject: {fileID: 1}\n"
                     "  m_Father: {fileID: 0}\n", encoding="utf-8")
    scene = root / "Assets/Scenes/Main.unity"
    _meta(scene, "1" * 32)
    # The start scene holds a field that points at the shop window, as a converted start scene points at its login.
    scene.write_text("--- !u!114 &5\nMonoBehaviour:\n  m_ReferenceResolution: {x: 720, y: 1280}\n  m_MatchWidthOrHeight: 0\n"
                     "  first: {fileID: 100100000, guid: " + "c" * 32 + ", type: 3}\n", encoding="utf-8")
    (root / "ProjectSettings/EditorBuildSettings.asset").write_text(
        "EditorBuildSettings:\n  m_Scenes:\n  - enabled: 1\n    path: Assets/Scenes/Main.unity\n    guid: " + "1" * 32 + "\n",
        encoding="utf-8")
    code = root / "Assets/Scripts/Open.cs"
    _meta(code, "2" * 32)
    code.write_text('class Open { void Go() { Load("UI/Shop/ShopWindow"); Load("UI/Reward/RewardPopup.prefab"); } }\n',
                    encoding="utf-8")
    editor_code = root / "Assets/Editor/Plan.json"
    editor_code.parent.mkdir(parents=True)
    editor_code.write_text('["Assets/UI/Item/CoinItem.prefab"]', encoding="utf-8")
    return root


FAKE_EDITOR = r'''#!/usr/bin/env python3
"""Stands in for Unity in tests: reads the spec and writes a picture per Prefab the way the renderer does."""
import json, os, sys
from pathlib import Path
from PIL import Image, ImageDraw
args = sys.argv
spec = json.loads(Path(args[args.index("-greaAnalyzeSpec") + 1]).read_text())
project = Path(args[args.index("-projectPath") + 1])
assert (project / "Assets/GreaAnalyze/Editor/GreaAnalyzePrefabShots.cs").is_file(), "renderer not in the copy"
mode = os.environ.get("FAKE_EDITOR_MODE", "ok")
if mode == "compile":
    Path(args[args.index("-logFile") + 1]).write_text("Assets/X.cs(1,1): error CS0103: The name 'x' does not exist\n")
    sys.exit(1)
out = Path(spec["output"])
(out / "shots").mkdir(exist_ok=True)
for i, prefab in enumerate(spec["prefabs"]):
    if mode == "crash" and i == 1:
        sys.exit(134)
    row = dict(index=i, prefab=prefab, status="ok", nodes=3, missingScripts=0, milliseconds=20, texts=["Shop"])
    if prefab.endswith("Broken.prefab"):
        row.update(status="failed", error="NullReferenceException: boom")
    else:
        image = Image.new("RGBA", (spec["width"], spec["height"]), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rectangle((100, 300, 650, 1000), fill=(200, 80 + 40 * i, 60, 255))
        if not prefab.endswith("BagView.prefab"):  # the bag window comes out empty: content only at run time
            for k in range(10):
                draw.rectangle((140 + (k % 3) * 160, 340 + k * 60, 260 + (k % 3) * 160, 370 + k * 60), fill=(250, 250, 250, 255))
        if prefab.endswith("Bar.prefab"):
            image = Image.new("RGBA", (spec["width"], spec["height"]), (0, 0, 0, 0))
            draw = ImageDraw.Draw(image)
            draw.rectangle((0, 1180, 749, 1333), fill=(40, 40, 60, 255))
            for k in range(5):
                draw.ellipse((40 + k * 140, 1200, 140 + k * 140, 1300), fill=(240, 200, 80, 255))
        row["image"] = "shots/%05d.png" % i
        image.save(out / row["image"])
    with open(out / "shots.jsonl", "a") as handle:
        handle.write(json.dumps(row) + "\n")
'''


def fake_editor(folder):
    path = folder / "Unity"
    path.write_text("#!" + __import__("sys").executable + "\n" + FAKE_EDITOR.split("\n", 1)[1], encoding="utf-8")
    path.chmod(0o755)
    return path
