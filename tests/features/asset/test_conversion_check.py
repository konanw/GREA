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
