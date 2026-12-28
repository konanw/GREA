"""Make the package: an app folder whose program is player.py. A real project would start its engine here."""
from pathlib import Path
import plistlib
import shutil

root = Path(__file__).parents[1]
app = root / "Build/Stall.app"
shutil.rmtree(app, ignore_errors=True)
program = app / "Contents/MacOS/Stall"
program.parent.mkdir(parents=True)
shutil.copyfile(root / "player.py", program)
program.chmod(0o755)
shutil.copyfile(root / "Content/prices.txt", program.with_name("prices.txt"))
(app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Stall", "LSBackgroundOnly": True}))
print("BUILD Succeeded")
