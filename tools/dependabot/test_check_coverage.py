"""check_coverage.py's tests, offline: given file lists stand in for git."""

import unittest

import check_coverage

CONFIG = """version: 2
updates:
  - package-ecosystem: docker
    directories:
      - /services/gateway
      # a comment inside the list
      - "/tools/migrate"
    schedule:
      interval: weekly

  - package-ecosystem: cargo
    directory: /services/gateway
    ignore:
      - dependency-name: rand
        versions: [">= 0.9"]

  - package-ecosystem: github-actions
    directory: /
"""

PATHS = [
    "services/gateway/Dockerfile",
    "services/gateway/Cargo.toml",
    "services/gateway/Cargo.lock",
    "tools/migrate/Dockerfile",
    "spikes/s1/svc-rust/Cargo.toml",
    "deploy/deployer/testdata/standin/Dockerfile",
    "compose.yaml",
]


class Listed(unittest.TestCase):
    def test_both_forms(self):
        self.assertEqual(
            check_coverage.listed(CONFIG),
            {
                "docker": {"/services/gateway", "/tools/migrate"},
                "cargo": {"/services/gateway"},
                "github-actions": {"/"},
            },
        )

    def test_a_list_ends_at_the_next_key(self):
        # ignore's `- dependency-name` item isn't a folder.
        self.assertNotIn("dependency-name:", str(check_coverage.listed(CONFIG)))


class Problems(unittest.TestCase):
    def test_covered(self):
        self.assertEqual(check_coverage.problems(CONFIG, PATHS), [])

    def test_a_new_rust_service(self):
        found = check_coverage.problems(CONFIG, PATHS + ["services/orders/Cargo.toml", "services/orders/Dockerfile"])
        self.assertEqual(len(found), 2)
        self.assertTrue(found[0].startswith("/services/orders: has a cargo manifest"))
        self.assertTrue(found[1].startswith("/services/orders: has a docker manifest"))

    def test_a_root_manifest(self):
        found = check_coverage.problems(CONFIG, PATHS + ["package.json"])
        self.assertEqual(found, ["/: has a npm manifest, but isn't in .github/dependabot.yml's npm directories"])

    def test_a_removed_folder(self):
        found = check_coverage.problems(CONFIG, [p for p in PATHS if not p.startswith("tools/migrate/")])
        self.assertEqual(found, ["/tools/migrate: in .github/dependabot.yml's docker directories, but has no docker manifest"])

    def test_spikes_and_testdata_are_skipped(self):
        self.assertEqual(check_coverage.manifests(PATHS)["docker"], {"/services/gateway", "/tools/migrate"})



if __name__ == "__main__":
    unittest.main()
