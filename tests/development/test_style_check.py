"""Small made-up sources: each rule finds its own problem, and code that only looks like one is left alone."""
import json
import subprocess

import pytest

from grea.development.source_text import Source
from grea.development.style_check import check
from grea.kernel.errors import DevelopmentError

CSHARP = '''using System;
using static Demo.Rules.Prices;
using Kit = Demo.View.Kit;

namespace Demo
{
    // a { brace; in a comment; is no code
    [Serializable]
    public class Shop<T> where T : class
    {
        public int Gold { get; private set; } = 3;
        static readonly int[] Sizes = new[] { 1, 2 };
        const string Path = @"C:\\"; const string Raw = $"{Gold} ; {{x}}";

        public Shop(int gold = 1)
        {
            for (var i = 0; i < 3; i++) Gold += i;
        }

        #region Buying (and more)
        [Obsolete("a; b")]
        public void Buy<K>(K item)
            where K : struct
        {
            Action act = () =>
            {
                Gold--;
            };
            if (Gold > 0) { act(); Gold = 0; }
        }

        public static bool operator ==(Shop<T> a, Shop<T> b)
        {
            return true;
        }
    }
}
'''
GO = '''package shop

import (
	"fmt"
	str "demo/server/internal/view"
)

var prices = map[string]int{"a;b": 1}

const (
	first = 1
)

// Buy takes { the gold; and more
func Buy(gold int) (int, error) {
	if left := gold - 1; left > 0 {
		return left, nil
	}
	for i := 0; i < 3; i++ {
		fmt.Println(`raw ; "text"`, i)
	}
	a := 1; b := 2
	return a + b, func() error { return str.Fail }()
}
'''
PYTHON = '''import os; import sys
from demo.view import page

class Shop:
    def buy(self, gold):
        """Text; with a semicolon."""
        def inner():
            return f"{gold}; {self}"
        return inner()
'''


def functions(text, suffix):
    return sorted(Source(text, suffix).functions())


def test_functions_of_each_language():
    lines = CSHARP.split("\n")
    assert [lines[first - 1].strip() for first, _ in functions(CSHARP, ".cs")] == ["public Shop(int gold = 1)", '[Obsolete("a; b")]', "public static bool operator ==(Shop<T> a, Shop<T> b)"]
    assert [last - first + 1 for first, last in functions(CSHARP, ".cs")] == [4, 10, 4]
    assert functions(GO, ".go") == [(15, 24)]
    assert functions(PYTHON, ".py") == [(5, 9)]


def test_statements_on_a_line():
    assert [CSHARP.split("\n")[number - 1].split()[0] for number in Source(CSHARP, ".cs").crowded()] == ["const", "if"]
    assert list(Source(GO, ".go").crowded()) == [22]
    assert list(Source(PYTHON, ".py").crowded()) == [1]


def test_strings_and_imports():
    assert [text for _, text in Source(CSHARP, ".cs").strings] == ['@"C:\\"', '$"{Gold} ; {{x}}"', '"a; b"']
    assert "comment" not in Source(CSHARP, ".cs").code and Source(CSHARP, ".cs").code.count("\n") == CSHARP.count("\n")
    assert [name for _, name in Source(CSHARP, ".cs").uses()] == ["System", "Demo.Rules.Prices", "Demo.View.Kit"]
    assert [name for _, name in Source(GO, ".go").uses()] == ["fmt", "demo/server/internal/view"]
    assert [name for _, name in Source(PYTHON, ".py").uses()] == ["os", "demo.view"]


@pytest.fixture
def project(tmp_path):
    files = {"Server/rules/shop.go": GO, "Server/rules/shop_test.go": GO.replace("Buy", "TestBuy"), "Server/rules/made.pb.go": "x" * 300 + "\n", "Client/商店.cs": CSHARP, "Client/tmp_try.cs": "class A {}\n",
             "Tools/make.py": PYTHON, "Library/copy.cs": "y" * 300}
    for name, text in files.items():
        (tmp_path / "game" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "game" / name).write_text(text, encoding="utf-8")

    def configure(*groups):
        path = tmp_path / "game/style.json"
        path.write_text(json.dumps(dict(contract="grea-style-check/1", groups=list(groups)), ensure_ascii=False), encoding="utf-8")
        return path

    return tmp_path / "game", configure


def found(result):
    return [(row["rule"], row["file"], row["line"]) for row in result["problems"]]


def test_every_rule_names_file_and_line(project, tmp_path):
    root, configure = project
    result = check(configure(
        dict(id="server", files=["Server/*.go"], exclude=["*.pb.go"], tests=["*_test.go"], maxLine=60, maxFunction=9, maxFile=30, oneStatementPerLine=True,
             forbiddenUse=[dict(files=["Server/rules/*"], pattern="/internal/view$", reason="rules must not know the view")]),
        dict(id="client", files=["Client/*.cs"], forbiddenNames=[r"(^|/)tmp_"],
             forbiddenText=[dict(pattern="a;", where="strings", reason="no sentences in code"), dict(pattern=r"\bbrace\b", where="code", reason="comments do not count")]),
        dict(id="tools", files=["Tools/*"], maxLine=200)), output=tmp_path / "out")
    assert result["status"] == "partial" and found(result) == [
        ("file-name", "Client/tmp_try.cs", None), ("long-function", "Server/rules/shop.go", 15), ("crowded-line", "Server/rules/shop.go", 22), ("crowded-line", "Server/rules/shop_test.go", 22),
        ("forbidden-text", "Client/商店.cs", 21), ("forbidden-use", "Server/rules/shop.go", 5)]
    assert "rules must not know the view" in result["problems"][-1]["text"]
    assert [group["files"] for group in result["groups"]] == [2, 2, 1]
    assert json.loads((tmp_path / "out/style-check.json").read_text(encoding="utf-8"))["problems"] == result["problems"]


def test_old_problems_are_allowed_but_not_more(project):
    root, configure = project
    group = dict(id="all", files=["Server/*.go"], exclude=["*.pb.go"], oneStatementPerLine=True)
    assert check(configure(dict(group, allowed={"crowded-line": 1})))["problemCount"] == 2
    assert check(configure(dict(group, allowed={"crowded-line": 2})))["status"] == "ok"
    result = check(configure(dict(group, allowed={"crowded-line": 5, "long-line": 1})))
    assert result["status"] == "ok" and result["groups"][0]["canLower"] == {"crowded-line": 2, "long-line": 0}


def test_a_group_without_files_is_no_pass(project):
    root, configure = project
    with pytest.raises(DevelopmentError) as error:
        check(configure(dict(id="gone", files=["Old/*.cs"], maxLine=100)))
    assert "gone" in str(error.value)
    with pytest.raises(DevelopmentError):
        check(configure(dict(id="wrong", files=["*"], forbiddenNames=["("])))


def test_git_decides_which_files_count(project):
    root, configure = project
    config = configure(dict(id="all", files=["*.cs"], maxLine=100))
    assert [row["file"] for row in check(config)["problems"]] == []  # Library is skipped without Git
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(root)]
    for words in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "all"]):
        subprocess.run([*git, *words], check=True)
    assert [row["file"] for row in check(config)["problems"]] == ["Library/copy.cs"]  # somebody committed it
    (root / "Client/new.cs").write_text("z" * 120, encoding="utf-8")
    assert [row["file"] for row in check(config, changed="HEAD")["problems"]] == ["Client/new.cs"]
