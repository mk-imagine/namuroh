"""Tests the release workflow's shell: python3 -m unittest discover -s tools/release -p 'test_*.py'

GitHub runs a step with no shell named as `bash -e`, without pipefail, so a
pipeline's failure is only its last command's: `record.sh | tee` passed with
nothing published. `shell: bash`, named, adds `-o pipefail`. Read as text:
the standard library has no YAML parser.
"""

import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/release.yaml"


class Shell(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()

    def test_every_step_gets_pipefail_by_default(self):
        self.assertRegex(self.text, r"(?m)^defaults:\n  run:\n    shell: bash\n")

    def test_nothing_names_another_shell(self):
        self.assertEqual(re.findall(r"(?m)^[ -]*shell:.*$", self.text), ["    shell: bash"])


if __name__ == "__main__":
    unittest.main()
