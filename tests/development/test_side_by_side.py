"""Made-up pictures, and recordings in which a white square appears at a known second."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image
import pytest

from grea.contracts.side_by_side import CONTRACT
from grea.development.side_by_side import read_plan, compare, single
from grea.kernel.errors import DevelopmentError

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")


def picture(path, size, colour):
    Image.new("RGB", size, colour).save(path)
    return path


def recording(path, white, seconds=4, size="120x200"):
    """Black, and white from the given second on."""
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"color=black:s={size}:r=30:d={seconds}",
                    "-vf", f"drawbox=c=white:t=fill:enable='gte(t,{white})'", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def plan(*pairs, **more):
    return dict(contract=CONTRACT, pairs=[dict(dict(title=pair["id"]), **pair) for pair in pairs], **more)


def test_pictures_of_different_size_stand_at_one_width(tmp_path):
    picture(tmp_path / "原版.png", (300, 600), "red")
    picture(tmp_path / "现在 的.png", (750, 1334), "blue")
    result = compare(plan(dict(id="shop", title="没钱时的商店", note="价格变红", reference=dict(file="原版.png"), candidate=dict(file="现在 的.png")),
                          names=["原版", "现在"]), tmp_path, tmp_path / "out", width=300)
    assert result["status"] == "ok" and result["pictures"] == ["shop.jpg"]
    with Image.open(tmp_path / "out/shop.jpg") as sheet:
        assert sheet.width == 624 and sheet.height == 52 + 600
        assert sheet.getpixel((150, 300))[0] > 200 and sheet.getpixel((474, 300))[2] > 200
    page = (tmp_path / "out/index.html").read_text(encoding="utf-8")
    assert "没钱时的商店" in page and "价格变红" in page and "原版" in page
    report = json.loads((tmp_path / "out/side-by-side.json").read_text(encoding="utf-8"))
    assert report["pairs"][0]["sizes"] == [[300, 600], [750, 1334]] and len(report["pairs"][0]["reference"]["sha256"]) == 64


def test_what_cannot_be_shown_is_listed_and_the_rest_is_shown(tmp_path):
    picture(tmp_path / "a.png", (300, 300), "red")
    (tmp_path / "broken.png").write_bytes(b"no picture")
    result = compare(plan(dict(id="gone", reference=dict(file="a.png"), candidate=dict(file="not-made-yet.png")),
                          dict(id="broken", reference=dict(file="a.png"), candidate=dict(file="broken.png")),
                          dict(id="crop", reference=dict(file="a.png", crop=[0, 0, 400, 10]), candidate=dict(file="a.png")),
                          dict(id="good", reference=dict(file="a.png", crop=[0, 0, 100, 50]), candidate=dict(file="a.png"))), tmp_path, tmp_path / "out")
    assert result["status"] == "partial" and result["pictures"] == ["good.jpg"]
    problems = {row["id"]: row["problem"] for row in result["notShown"]}
    assert "not-made-yet.png" in problems["gone"] and "cannot be read" in problems["broken"] and "crop" in problems["crop"]


@needs_ffmpeg
def test_recordings_are_aligned_at_the_event(tmp_path):
    recording(tmp_path / "ref.mp4", 2.0)
    recording(tmp_path / "now.mp4", 1.0, size="240x320")
    result = compare(plan(dict(id="hit", reference=dict(file="ref.mp4", at=1.5), candidate=dict(file="now.mp4", at=0.5), seconds=1, frames=4)),
                     tmp_path, tmp_path / "out", width=240)
    assert result["status"] == "ok", result
    row = json.loads((tmp_path / "out/side-by-side.json").read_text(encoding="utf-8"))["pairs"][0]
    assert row["times"] == [0, 0.25, 0.5, 0.75]
    with Image.open(tmp_path / "out/hit.jpg") as sheet:
        # Both squares are black in the first two columns and white in the last two.
        for top in (52 + 100, 52 + 400 + 52 + 100):
            assert [sheet.getpixel((column * 244 + 120, top))[0] > 128 for column in range(4)] == [False, False, True, True]
    if row["video"]:
        said = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height,duration", "-of", "csv=p=0", str(tmp_path / "out/hit.mp4")],
                              capture_output=True, text=True).stdout.strip().split(",")
        assert said[:2] == ["480", "400"] and abs(float(said[2]) - 1) < 0.1


@needs_ffmpeg
def test_a_recording_that_ends_too_early_is_said(tmp_path):
    recording(tmp_path / "ref.mp4", 1, seconds=2)
    result = compare(plan(dict(id="late", reference=dict(file="ref.mp4", at=1.5), candidate=dict(file="ref.mp4"), seconds=2)), tmp_path, tmp_path / "out")
    assert result["status"] == "partial" and result["notShown"][0]["problem"].startswith("Reference: The recording has no picture")


def test_one_pair_from_the_command_line(tmp_path):
    a, b = picture(tmp_path / "a.png", (300, 300), "red"), picture(tmp_path / "b.png", (300, 300), "blue")
    done = subprocess.run([sys.executable, "-m", "grea.cli", "evidence", "side-by-side", str(a), str(b), "--names", "原版", "现在", "--out", str(tmp_path / "out")],
                          capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(done.stdout)["result"]["verification"]["visual"] == "not_run"
    assert (tmp_path / "out/pair.jpg").is_file()
    both = subprocess.run([sys.executable, "-m", "grea.cli", "evidence", "side-by-side", str(a), str(b), "--plan", "x.json", "--out", str(tmp_path / "other")],
                          capture_output=True, text=True, encoding="utf-8")
    assert both.returncode == 3 and not (tmp_path / "other").exists()


def test_wrong_values_are_refused(tmp_path):
    with pytest.raises(DevelopmentError) as error:
        single("a.mp4", "b.mp4", dict(frames=1))
    assert "frames" in str(error.value)


def test_the_example_list_shows_every_pair(tmp_path):
    document, folder = read_plan(Path(__file__).resolve().parents[2] / "examples/remake-design/对照.json")
    result = compare(document, folder, tmp_path / "out", width=225)
    assert result["status"] == "ok" and result["pictures"] == ["market.jpg", "ranking.jpg"]
