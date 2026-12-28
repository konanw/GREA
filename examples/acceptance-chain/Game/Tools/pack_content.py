"""Write the table that is packed into the game. It is under version control, so this changes the working tree."""
import json
from pathlib import Path

root = Path(__file__).parents[1]
prices = json.loads((root / "Rules/prices.json").read_text(encoding="utf-8"))
(root / "Content/prices.txt").write_text("".join(f"{name}={prices[name]}\n" for name in sorted(prices)), encoding="utf-8", newline="\n")
print(f"packed {len(prices)} prices")
