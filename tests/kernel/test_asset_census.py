"""Asset kinds shared by the package analysis and the art inventory of a project."""
import unittest

from grea.kernel.asset_census import KINDS, LABELS, Census, kind_of


class AssetCensus(unittest.TestCase):
    def test_names_and_magic(self):
        rows = {"ui/a.png": "image", "Assets/UI/Shop.prefab": "prefab", "Assets/Main.unity": "scene",
                "hero_ske.json": "dragonbones", "hero.skel.bytes": "spine", "Hero.model3.json": "live2d",
                "Assets/Hero.mat": "material", "Assets/Run.anim": "animation", "Hot.dll.bytes": "code",
                "data.unity3d": "bundle", "lib/arm64-v8a/libgame.so": "native-code", "a.ogg": "audio", "f.ttf": "font"}
        for name, kind in rows.items():
            self.assertEqual(kind_of(name), kind, name)
        self.assertEqual(kind_of("0000000000000000f000000000000000", b"UnityFS\0"), "bundle")
        self.assertEqual(kind_of("blob", b"\x89PNG\r\n"), "image")
        self.assertEqual(kind_of("blob"), "other")
        self.assertEqual(set(LABELS), set(KINDS))

    def test_census_rows(self):
        census = Census(examples=1)
        census.add_file("a.png", 10)
        census.add_file("b.png", 5)
        census.add_file("c.mp3", 7)
        self.assertEqual(census.get("image"), dict(kind="image", files=2, bytes=15, examples=["a.png"]))
        self.assertEqual([row["kind"] for row in census.as_rows()], ["image", "audio"])
        self.assertEqual(census.total(), 22)
        self.assertEqual(census.get("video")["files"], 0)


if __name__ == "__main__":
    unittest.main()
