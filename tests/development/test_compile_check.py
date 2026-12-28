"""A made-up project with the records Unity leaves behind, and a small program in place of the C# compiler.

The program understands two things: a source line `uses Name` needs a reference to Name.dll, and `BROKEN` is an error."""
import json
import os
import re
import sys

import pytest

from grea.development import compile_check
from grea.development.compile_check import check
from grea.kernel.errors import DevelopmentError

COMPILER = r'''
import re, sys
lines = open(sys.argv[2][1:], encoding="utf-8").read().splitlines()
linked = {re.sub(r"(\.ref)?\.dll$", "", line[4:-1].replace("\\", "/").rpartition("/")[2]) for line in lines if line.startswith('-r:"')}
bad = 0
for line in lines:
    if line.startswith('"'):
        for number, text in enumerate(open(line[1:-1], encoding="utf-8"), 1):
            need = re.match(r"uses (\S+)", text)
            if "BROKEN" in text or need and need[1] not in linked:
                bad = 1
                print(f"{line[1:-1]}({number},1): error CS0246: {'broken' if 'BROKEN' in text else need[1]}")
out = next(line[6:-1] for line in lines if line.startswith('-out:"'))
assert "/noconfig" in sys.argv and "-skipanalyzers+" in lines
if not bad:
    open(out, "w").close()
sys.exit(bad)
'''
FILES = {
    "Assets/规则/Rules.asmdef": dict(name="Demo.Rules"),
    "Assets/规则/Price.cs": "class Price {}\n",
    "Assets/View/View.asmdef": dict(name="Demo.View", references=["GUID:" + "a" * 32], overrideReferences=True, precompiledReferences=["Kit.dll"]),
    "Assets/View/Page.cs": "uses Demo.Rules\nuses Kit\nuses UnityEngine\n",
    "Assets/View/Sample~/Ignored.cs": "BROKEN\n",
    "Assets/Phone/Phone.asmdef": dict(name="Demo.Phone", includePlatforms=["Android"]),
    "Assets/Phone/Phone.cs": "BROKEN\n",
    "Assets/Loose.cs": "uses Demo.Rules\n",
    "Assets/Editor/Menu.cs": "uses Assembly-CSharp\n",
    "Packages/manifest.json": dict(dependencies={"com.unity.ugui": "2.0.0"}),
}


def write(root, files):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")


def compiled(root, links, *, player=False):
    """What Unity writes when it compiled the assemblies of ``links``."""
    name, folder = ("22P" if player else "11E"), root / "Library/Bee/artifacts"
    folder = folder / f"{name}.dag"
    folder.mkdir(parents=True, exist_ok=True)
    for assembly, references in links.items():
        lines = ["-target:library", f'-out:"Library/Bee/artifacts/{name}.dag/{assembly}.dll"', "/debug:portable", "-define:UNITY_6000", '"Assets/Gone.cs"',
                 *(f'-r:"{path}"' for path in references)]
        (folder / f"{assembly}.rsp").write_text("\n".join(lines), encoding="utf-8")
        (folder / f"{assembly}.ref.dll").write_bytes(b"")
    data = dict(Assemblies=[dict(Name=assembly) for assembly in links], OutputDirectory="Library/Bee/PlayerScriptAssemblies" if player else "Library/ScriptAssemblies")
    (root / f"Library/Bee/{name}-inputdata.json").write_text(json.dumps({"ScriptCompilationBuildProgram.Data.ScriptCompilationData": data}), encoding="utf-8")


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "我的 工程"
    write(root, FILES)
    (root / "Assets/规则/Rules.asmdef.meta").write_text("fileFormatVersion: 2\nguid: " + "a" * 32 + "\n", encoding="utf-8")
    old = os.stat(root).st_mtime - 100
    for path in root.rglob("*"):
        os.utime(path, (old, old))
    engine, built = "/Editor/UnityEngine.dll", "Library/Bee/artifacts/11E.dag/{}.ref.dll".format
    compiled(root, {"Demo.Rules": [engine], "Demo.View": [engine, built("Demo.Rules"), "Packages/kit/Kit.dll"],
                    "Assembly-CSharp": [built("Demo.Rules")], "Assembly-CSharp-Editor": [built("Assembly-CSharp")]})
    program = tmp_path / "compiler.py"
    program.write_text(COMPILER, encoding="utf-8")
    monkeypatch.setattr(compile_check, "_compiler", lambda data: [sys.executable, str(program)])
    return root


def test_a_good_project_is_clean_and_untouched(project):
    before = {path: path.stat().st_mtime_ns for path in project.rglob("*")}
    result = check(project)
    assert (result["status"], result["outcome"], result["compiled"], result["leftOut"]) == ("ok", "clean", 4, ["Demo.Phone"]), result
    assert before == {path: path.stat().st_mtime_ns for path in project.rglob("*")}


def test_an_error_is_named_and_what_depends_on_it_is_not_blamed(project, tmp_path):
    write(project, {"Assets/规则/New.cs": "class New {}\nBROKEN\n"})
    result = check(project, output=tmp_path / "out")
    assert result["status"] == "partial" and result["outcome"] == "errors" and result["errorCount"] == 1 and result["compiled"] == 0
    error = result["errors"][0]
    assert (error["assembly"], error["file"], error["line"], error["code"]) == ("Demo.Rules", "Assets/规则/New.cs", 2, "CS0246")
    assert {row["assembly"]: row["needs"] for row in result["notCompiled"]}["Demo.View"] == ["Demo.Rules"]
    assert json.loads((tmp_path / "out/compile-check.json").read_text(encoding="utf-8"))["errors"] == [error]


def test_references_added_since_then_are_followed(project):
    """A merge that adds a reference to an .asmdef does not need Unity to be opened first."""
    write(project, {"Packages/tools/Tool.dll": "", "Assets/规则/Rules.asmdef": dict(name="Demo.Rules", overrideReferences=True, precompiledReferences=["Tool.dll"]),
                    "Assets/规则/Uses.cs": "uses Tool\n", "Assets/规则/Wrong.cs": "uses Nothing\n"})
    result = check(project)
    assert [error["text"] for error in result["errors"]] == ["Nothing"]


def test_a_new_assembly_and_a_new_package_are_not_called_good(project):
    write(project, {"Assets/New/New.asmdef": dict(name="Demo.New"), "Assets/New/New.cs": "BROKEN\n", "Packages/manifest.json": dict(dependencies={})})
    result = check(project)
    assert result["status"] == "partial" and result["outcome"] == "incomplete" and not result["errors"]
    assert [row["assembly"] for row in result["notChecked"]] == ["Demo.New", None]


def test_a_copy_that_was_never_opened_uses_another_one(project, tmp_path):
    copy = tmp_path / "copy"
    write(copy, FILES)
    (copy / "Assets/规则/Rules.asmdef.meta").write_text("guid: " + "a" * 32 + "\n", encoding="utf-8")
    with pytest.raises(DevelopmentError) as error:
        check(copy)
    assert error.value.code == "COMPILE_CHECK_CONTEXT"
    result = check(copy, library=project)
    assert result["outcome"] == "clean" and result["leftOut"] == ["Demo.Phone"], result
    write(copy, {"Assets/View/Page.cs": "BROKEN\n"})
    assert check(copy, library=project)["errorCount"] == 1 and check(project)["errorCount"] == 0


def test_player_settings_leave_the_editor_out(project):
    with pytest.raises(DevelopmentError):
        check(project, player=True)
    compiled(project, {"Demo.Rules": [], "Demo.View": ["/Editor/UnityEngine.dll", "Library/Bee/artifacts/22P.dag/Demo.Rules.ref.dll", "Kit.dll"], "Assembly-CSharp": ["Demo.Rules.dll"]}, player=True)
    result = check(project, player=True)
    assert result["outcome"] == "clean" and result["target"] == "player" and result["leftOut"] == ["Assembly-CSharp-Editor", "Demo.Phone"], result


def test_the_compiler_of_the_project_is_found_or_named(tmp_path):
    roslyn, runtime = tmp_path / "sdk/Roslyn", tmp_path / "sdk"
    data = dict(DotnetRoslynPath=str(roslyn), DotnetRuntimePath=str(runtime))
    with pytest.raises(DevelopmentError) as error:
        compile_check._compiler(data)
    assert error.value.code == "COMPILE_CHECK_EDITOR"
    write(tmp_path, {"sdk/dotnet": "", "sdk/Roslyn/csc.dll": ""})
    assert compile_check._compiler(data)[1].endswith("csc.dll")
    write(tmp_path, {"sdk/Roslyn/bincore/csc.dll": ""})
    assert re.search(r"bincore.csc\.dll$", compile_check._compiler(data)[1])
