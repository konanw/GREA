"""GREA installed below a linked directory reads its own files; user input stays strict (#17)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import grea

SOURCE = Path(grea.__file__).resolve().parents[1]

PROBE = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import grea
from grea.development import adoption, payload
from grea.development.implementation import identity
from grea.development.unity import identity as unity_identity
from grea.kernel.errors import DevelopmentError
from grea.kernel.io import read, safe
from grea.recovery import adoption as recovery_adoption
result = {
    'package': grea.__file__,
    'identity': identity(),
    'unity': unity_identity(),
    'payload': payload.algorithm(),
    'adoption': adoption.algorithm_id(),
    'recoveryAdoption': recovery_adoption.algorithm_id(),
}
from grea.development import qa_steps
result['qaTargets'] = len(read(qa_steps.TARGETS / 'GreaDevelopmentPlayInput.cs')) > 0
try:
    safe(Path(sys.argv[2]))
    result['userInput'] = 'accepted'
except DevelopmentError as error:
    result['userInput'] = error.code
print(json.dumps(result))
"""


def probe(entry, user_input):
    env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}
    done = subprocess.run([sys.executable, '-I', '-B', '-c', PROBE, str(entry), str(user_input)],
                          capture_output=True, text=True, env=env, timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr[-2000:])
    return json.loads(done.stdout)


class LinkedInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def expected(self):
        return probe(SOURCE, SOURCE / 'grea' / '__init__.py')

    def check(self, entry):
        expected, linked = self.expected(), probe(entry, entry / 'grea' / '__init__.py')
        self.assertEqual(linked['package'], str(SOURCE / 'grea' / '__init__.py'))
        for key in ('identity', 'unity', 'payload', 'adoption', 'recoveryAdoption', 'qaTargets'):
            self.assertEqual(linked[key], expected[key], key)
        self.assertEqual(expected['userInput'], 'accepted')
        # A path the user passes in through the link is still rejected.
        self.assertEqual(linked['userInput'], 'SYMLINK_PATH')

    def test_install_directory_is_a_link(self):
        link = self.root / 'linked-src'
        link.symlink_to(SOURCE, target_is_directory=True)
        self.check(link)

    def test_package_directory_is_a_link(self):
        entry = self.root / 'entry'
        entry.mkdir()
        (entry / 'grea').symlink_to(SOURCE / 'grea', target_is_directory=True)
        self.check(entry)


if __name__ == '__main__':
    unittest.main()
