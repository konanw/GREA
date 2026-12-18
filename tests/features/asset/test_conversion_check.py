"""asset check-conversion reports what it could not check instead of calling an empty project clean."""
import argparse

from grea.features.asset import conversion_repairs


def run(project, output, **options):
    return conversion_repairs._check(argparse.Namespace(project=str(project), output=str(output), jobs=1,
                                                        source_version=options.get("versions", []),
                                                        bundles=options.get("bundles", [])))


def test_a_project_without_content_is_not_checked(tmp_path):
    (tmp_path / "project/Assets").mkdir(parents=True)
    data = run(tmp_path / "project", tmp_path / "out", versions=["2021.3.30f1"])
    assert data["status"] == "not_checked" and data["found"] == []
    assert data["notChecked"] == sorted(data["checks"])


def test_a_project_with_some_content_lists_the_checks_it_could_not_run(tmp_path):
    assets = tmp_path / "project/Assets"
    assets.mkdir(parents=True)
    (assets / "Show.anim").write_text("%YAML 1.1\n--- !u!74 &7400000\nAnimationClip:\n  m_Name: Show\n")
    data = run(tmp_path / "project", tmp_path / "out")
    assert data["status"] == "partial" and data["checks"]["materialCurves"]["status"] == "clean"
    assert "shaderVariants" in data["notChecked"] and "materialCurves" not in data["notChecked"]


def verdict(tmp_path, monkeypatch, rows):
    from grea.recovery.unity import unity_conversion_check
    monkeypatch.setattr(unity_conversion_check, "check", lambda *args: rows)
    (tmp_path / "project/Assets").mkdir(parents=True, exist_ok=True)
    return run(tmp_path / "project", tmp_path / ("out-%d" % len(list(tmp_path.iterdir()))))


def test_content_the_project_lacks_is_listed_without_changing_a_clean_verdict(tmp_path, monkeypatch):
    clean = {"status": "clean", "files": 0, "examined": 3}
    absent = {"status": "not_checked", "cause": "no-content", "reason": "no Spine atlas page in Assets/"}
    needs = {"status": "not_checked", "cause": "needs-input", "reason": "pass --bundles"}
    data = verdict(tmp_path, monkeypatch, dict(clipPaths=clean, spineTextures=absent))
    assert (data["status"], data["notChecked"], data["missingInput"]) == ("clean", ["spineTextures"], [])
    data = verdict(tmp_path, monkeypatch, dict(clipPaths=clean, spineTextures=absent, trimmedSprites=needs))
    assert (data["status"], data["notChecked"], data["missingInput"]) == (
        "partial", ["spineTextures", "trimmedSprites"], ["trimmedSprites"])
    assert verdict(tmp_path, monkeypatch, dict(spineTextures=absent))["status"] == "not_checked"
    assert verdict(tmp_path, monkeypatch, dict(spineTextures=absent, trimmedSprites=needs))["status"] == "not_checked"
