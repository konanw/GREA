"""One old name in each kind of place, and texts that only look like one."""
import json
import subprocess
import sys

import pytest

from grea.development.rename_check import check
from grea.kernel.errors import DevelopmentError


def escaped(text):
    return "".join(f"\\u{ord(letter):04X}" if ord(letter) > 126 else letter for letter in text)


PREFAB = f'''%YAML 1.1
--- !u!1 &1
GameObject:
  m_Name: 公会
--- !u!114 &2
MonoBehaviour:
  m_text: "{escaped('加入公')}\\
    {escaped('会以后')}"
  m_fontAsset: {{fileID: 0}}
--- !u!114 &3
MonoBehaviour:
  m_Text: join the Guild and
    then go on
  hint: Guild
--- !u!1001 &4
PrefabInstance:
  m_Modification:
    m_Modifications:
    - target: {{fileID: 2}}
      propertyPath: m_text
      value: "{escaped('公会会长')}"
      objectReference: {{fileID: 0}}
    - target: {{fileID: 2}}
      propertyPath: m_IsActive
      value: 1
'''
FILES = {
    "Config/商店.json": json.dumps(dict(rows=[dict(id=1, name="公会令", code="公会"), dict(id=2, name="宗门公会殿", tips=["Guilds", "guild"])]), ensure_ascii=False),
    "UI/Page.prefab": PREFAB,
    "Code/Page.cs": '// 公会 in a comment\nclass Page { string a = "公会", b = "guildhall", c = "\\u516C\\u4F1A"; }\n',
    "Texts/help.txt": "第一行\n公会在这里\n",
}


@pytest.fixture
def project(tmp_path):
    for name, text in FILES.items():
        (tmp_path / "game" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "game" / name).write_text(text, encoding="utf-8")

    def run(**more):
        document = dict(dict(contract="grea-rename-check/1", renamed={"公会": "宗门", "Guild": "Clan"},
                             places=[dict(id="tables", files=["Config/*.json"]), dict(id="pages", files=["UI/*"]), dict(id="code", files=["*.cs"]), dict(id="help", files=["*.txt"])]), **more)
        path = tmp_path / "game/names.json"
        path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        return check(path)

    return run


def found(result):
    return [(row["file"].rpartition("/")[2], row["line"], row["where"], row["old"]) for row in result["problems"]]


def test_every_place_a_player_reads(project):
    result = project()
    assert result["status"] == "partial" and found(result) == [
        ("商店.json", None, "rows[0].name", "公会"), ("商店.json", None, "rows[0].code", "公会"), ("商店.json", None, "rows[1].name", "公会"),
        ("Page.prefab", 7, "m_text", "公会"), ("Page.prefab", 12, "m_Text", "Guild"), ("Page.prefab", 21, "m_text", "公会"),
        ("Page.cs", 2, None, "公会"), ("Page.cs", 2, None, "公会"), ("help.txt", 2, None, "公会")]
    assert result["problems"][3]["text"] == "加入公会以后" and result["problems"][3]["new"] == "宗门"
    assert result["places"] == [dict(id="tables", files=1, texts=5), dict(id="pages", files=1, texts=3), dict(id="code", files=1, texts=3), dict(id="help", files=1, texts=3)]


def test_an_old_name_inside_a_new_one_is_right(project):
    result = project(renamed={"公会": "宗门公会殿"}, places=[dict(id="tables", files=["Config/*.json"], fields=["name"])])
    assert found(result) == [("商店.json", None, "rows[0].name", "公会")]


def test_banned_names_and_accepted_ones(project):
    result = project(renamed={}, banned=["公会令", "公会"], places=[dict(id="tables", files=["Config/*.json"])],
                     accepted=[dict(files=["Config/*"], fields=["code"], names=["公会"], reason="only the program reads it")])
    assert [row[3] for row in found(result)] == ["公会令", "公会"] and result["accepted"] == 1 and result["problems"][0]["new"] is None


def test_what_cannot_be_read_is_no_pass(project, tmp_path):
    (tmp_path / "game/Config/broken.json").write_text("{", encoding="utf-8")
    result = project(renamed={"没有": "有"}, places=[dict(id="tables", files=["Config/*.json"])])
    assert (result["status"], result["outcome"]) == ("partial", "incomplete") and result["notRead"][0]["file"] == "Config/broken.json"
    with pytest.raises(DevelopmentError):
        project(places=[dict(id="gone", files=["Old/*"])])
    with pytest.raises(DevelopmentError):
        project(renamed={"公会": "公会"})


def test_command_line(project, tmp_path):
    project()
    done = subprocess.run([sys.executable, "-m", "grea.cli", "project", "rename-check", "--config", str(tmp_path / "game/names.json"), "--out", str(tmp_path / "out")],
                          capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 1 and json.loads(done.stdout)["result"]["data"]["problemCount"] == 9
    assert (tmp_path / "out/rename-check.json").is_file()
