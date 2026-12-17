"""All maintained Skill examples must resolve against the executable public interface."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
from check_skill_commands import check


class SkillExamplesTests(unittest.TestCase):
    def test_examples_use_real_commands_and_parameters(self):
        report = check(ROOT/"plugin/skills")
        self.assertTrue(report["ok"], report["errors"])
        self.assertGreater(report["examples"], 0)

    def test_listing_examples_accept_its_options_and_reject_unknown_names(self):
        from check_skill_commands import validate

        for example in ("commands", "commands --all", "commands --json --all", "commands code --all", "commands source convert --json"):
            validate(example.split(), True)
        for example in ("commands --every", "commands nothing", "commands source nothing --json", "commands --all nothing"):
            with self.subTest(example), self.assertRaises(ValueError):
                validate(example.split(), True)
