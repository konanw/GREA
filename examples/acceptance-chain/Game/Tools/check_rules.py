"""Merge check: every price is a whole number above zero."""
import json
from pathlib import Path

prices = json.loads((Path(__file__).parents[1] / "Rules/prices.json").read_text(encoding="utf-8"))
wrong = [name for name, price in prices.items() if type(price) is not int or price < 1]
print(f"failed: {', '.join(wrong)}" if wrong else f"{len(prices)} prices checked")
