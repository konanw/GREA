"""Three small tests that write a JUnit file, as most test runners can."""
from pathlib import Path
from xml.sax.saxutils import quoteattr

root = Path(__file__).parents[1]
rows = dict(line.split("=") for line in (root / "Content/prices.txt").read_text(encoding="utf-8").splitlines())
tests = {
    "table has goods": bool(rows),
    "names are sorted": list(rows) == sorted(rows),
    "nobody can afford everything": sum(map(int, rows.values())) > 60,
}
body = "".join(f"<testcase classname='Prices' name={quoteattr(name)}>" + ("" if okay else "<failure message='not so'/>") + "</testcase>"
               for name, okay in tests.items())
(root / "Logs").mkdir(exist_ok=True)
(root / "Logs/tests.xml").write_text(f"<testsuite tests='{len(tests)}'>{body}</testsuite>", encoding="utf-8")
print(f"{sum(tests.values())} of {len(tests)} tests passed")
raise SystemExit(not all(tests.values()))
