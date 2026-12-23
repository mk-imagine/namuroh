"""Offline tests for check_pairing.py: python3 -m unittest discover -s spikes/playwright-pairing"""

import tempfile
import unittest
from pathlib import Path

import check_pairing

DIGEST = "@sha256:" + "0" * 64


def tree(root: Path, image: str, pin_in: str, pin_txt: str) -> Path:
    browser = root / "tools/browser"
    browser.mkdir(parents=True)
    (browser / "Dockerfile").write_text(f"# comment\nFROM {image}\nUSER pwuser\n")
    (browser / "requirements.in").write_text(f"# comment\nplaywright=={pin_in}\npytest==9.2.0\n")
    (browser / "requirements.txt").write_text(
        f"greenlet==3.5.6 \\\n    --hash=sha256:00\nplaywright=={pin_txt} \\\n    --hash=sha256:11\n"
    )
    return root


def check(image: str, pin_in: str, pin_txt: str) -> list[str]:
    with tempfile.TemporaryDirectory() as d:
        return check_pairing.problems(check_pairing.versions(tree(Path(d), image, pin_in, pin_txt)))


class CheckPairing(unittest.TestCase):
    def test_agree(self):
        self.assertEqual(check(f"mcr.microsoft.com/playwright/python:v1.66.1-noble{DIGEST}", "1.66.1", "1.66.1"), [])

    def test_tag_without_distro_or_digest(self):
        self.assertEqual(check("mcr.microsoft.com/playwright/python:v1.67.0", "1.67.0", "1.67.0"), [])

    def test_image_moved_alone(self):  # #243
        errors = check(f"mcr.microsoft.com/playwright/python:v1.66.1-noble{DIGEST}", "1.66.0", "1.66.0")
        self.assertEqual(len(errors), 1)
        self.assertIn("Dockerfile FROM tag 1.66.1", errors[0])

    def test_pip_moved_alone(self):
        self.assertEqual(len(check(f"mcr.microsoft.com/playwright/python:v1.66.1-noble{DIGEST}", "1.67.0", "1.67.0")), 1)

    def test_in_and_txt_disagree(self):
        self.assertEqual(len(check(f"mcr.microsoft.com/playwright/python:v1.66.1-noble{DIGEST}", "1.66.1", "1.66.0")), 1)

    def test_other_image(self):
        errors = check("python:3.12-slim-trixie", "1.66.1", "1.66.1")
        self.assertEqual(errors, ["no Playwright version found in: Dockerfile FROM tag"])


if __name__ == "__main__":
    unittest.main()
