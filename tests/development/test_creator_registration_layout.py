import json
from pathlib import Path
import shutil
import tempfile
import unittest

from grea.common import GreaError
from grea.development.creator_registration_layout import stage
from grea.host.provider_tools import resolve
from grea.kernel.errors import DevelopmentError


class CreatorRegistrationLayoutTests(unittest.TestCase):
    def test_exact_initializer_order_and_ownership_survive_staging(self):
        try:
            dotnet = str(resolve("dotnet8", install=False))
        except GreaError:
            self.skipTest("The .NET 8 SDK is unavailable")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / "Input"
            source.mkdir()
            original = (
                'namespace Sample { public sealed partial class Registration { public static void Invoke() '
                '{ Initialize_2_0(); Initialize_1_0(); Initialize_3_0(); } } }\n'
            )
            (source / "Registration.cs").write_text(original)
            (source / "Registration.Initializers_0000.cs").write_text('''namespace Sample {
public sealed partial class Registration {
    private static void Initialize_1_0() { (Global.cc._RF).pop(); }
    private static void Initialize_2_0() { (Global.cc._RF).push(Module, "identity", "MarketCard"); }
    private static void Initialize_3_0() { Trace("shared"); }
}}
''')
            families = root / "families.json"
            families.write_text('[{"Prefix":"Market","Directory":"Activities/Market"}]')
            result = stage(source, "Registration", "ModuleRegistration", families, root / "Out", {"dotnet": dotnet})
            manifest = json.loads(Path(result["layout"]).read_text())
            self.assertEqual(manifest["InvocationOrder"], ["InitializeMarketCard_2_0", "InitializeMarketCard_1_0",
                                                          "InitializeShared_3_0"])
            self.assertEqual(result["identifiedInitializerCount"], 2)
            self.assertEqual(result["unityCompilation"], "not_run")
            candidate = Path(result["candidate"]) / "Activities/Market/MarketCard/MarketCard.g.cs"
            self.assertIn('"identity", "MarketCard"', candidate.read_text())
            self.assertEqual((source / "Registration.cs").read_text(), original)

    def test_a_class_outside_of_a_namespace_is_divided_too(self):
        try:
            dotnet = str(resolve("dotnet8", install=False))
        except GreaError:
            self.skipTest("The .NET 8 SDK is unavailable")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / "Input"
            source.mkdir()
            (source / "Shop.cs").write_text("public sealed partial class Shop { public static void Invoke() { Initialize_1_0(); } }\n")
            (source / "Shop.Initializers_0000.cs").write_text('''public sealed partial class Shop {
    private static void Initialize_1_0() { (Global.cc._RF).push(Module, "identity", "ShopWindow"); }
}
''')
            (root / "families.json").write_text('[{"Prefix":"Shop","Directory":"Store"}]')
            result = stage(source, "Shop", "Store", root / "families.json", root / "Out", {"dotnet": dotnet})
            text = (Path(result["candidate"]) / "Store/ShopWindow/ShopWindow.g.cs").read_text()
            self.assertEqual(text.count("{"), text.count("}"))
            self.assertNotIn("namespace", text)

    def test_rejects_output_overlapping_unity_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / "Assets/Game/Runtime"
            source.mkdir(parents=True)
            (root / "ProjectSettings").mkdir()
            (root / "ProjectSettings/ProjectVersion.txt").write_text("6000.0")
            (source / "Registration.cs").touch()
            (source / "Registration.Initializers_0000.cs").touch()
            families = root / "families.json"
            families.write_text("[]")
            with self.assertRaises(DevelopmentError) as error:
                stage(source, "Registration", "NewRegistration", families, root / "Assets/Candidate")
            self.assertEqual(error.exception.code, "OUTPUT_OVERLAP")
