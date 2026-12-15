"""The restore drill's offline parts (ADR 0009, #51): the fingerprint
comparison, the token and signing-key readers, and the drill's database
version against production's. The rest needs a database and runs only on
the VM (deploy/README.md, The restore drill).
  python3 -m unittest discover -s deploy/deployer -p 'test_*.py'
"""

import base64
import json
import re
import unittest
from pathlib import Path

import drill

ROOT = Path(__file__).resolve().parents[2]


class Compare(unittest.TestCase):
    def setUp(self):
        drill.checks.clear()

    def source(self):
        return {"scn": "100", "tables": {"SVC_WHOAMI.NOTES": "3:42"},
                "users": ["SVC_WHOAMI|OPEN|DATA"], "system grants": ["SVC_WHOAMI|CREATE TABLE"],
                "schema grants": [], "quotas": ["SVC_WHOAMI|DATA|-1"], "objects": ["SVC_WHOAMI|TABLE|VALID|1"]}

    def test_the_same_but_the_scn_passes(self):
        copy = dict(self.source(), scn="999")
        drill.compare(self.source(), copy)
        self.assertTrue(drill.checks and all(ok for ok, _ in drill.checks))

    def test_a_changed_table_fails_naming_it(self):
        copy = dict(self.source(), tables={"SVC_WHOAMI.NOTES": "2:41"})
        drill.compare(self.source(), copy)
        failed = [what for ok, what in drill.checks if not ok]
        self.assertEqual(len(failed), 1)
        self.assertIn("SVC_WHOAMI.NOTES", failed[0])

    def test_a_missing_grant_fails_naming_it(self):
        copy = dict(self.source(), **{"system grants": []})
        drill.compare(self.source(), copy)
        self.assertTrue(any(not ok and "-SVC_WHOAMI|CREATE TABLE" in what for ok, what in drill.checks))

    def test_a_key_only_one_side_has_fails(self):
        copy = self.source()
        del copy["quotas"]
        drill.compare(self.source(), copy)
        self.assertTrue(any(not ok and "quotas" in what for ok, what in drill.checks))


class Profiles(unittest.TestCase):
    def test_the_admin_folders_profiles_in_order(self):
        got = drill.profile_statements(ROOT / "migrations/_admin")
        names = [s.split()[2].lower() for s in got]
        self.assertEqual(names, ["svc_owner", "svc_app_2", "svc_keycloak", "db_backup"])
        self.assertTrue(all(not s.endswith(";") and "--" not in s for s in got))

    def test_every_profile_a_user_names_is_created(self):
        made = {s.split()[2].lower() for s in drill.profile_statements(ROOT / "migrations/_admin")}
        named = set()
        for f in (ROOT / "migrations/_admin").glob("*.sql"):
            named |= {m.lower() for m in re.findall(r"\bprofile\s+(\w+)\s*;", f.read_text(), re.I)}
        self.assertLessEqual(named, made)


class Readers(unittest.TestCase):
    def test_claims(self):
        payload = base64.urlsafe_b64encode(json.dumps({"namuroh_uid": "u-1"}).encode()).rstrip(b"=").decode()
        self.assertEqual(drill.claims(f"h.{payload}.s")["namuroh_uid"], "u-1")

    def test_keys_ignore_order(self):
        a = {"kid": "a", "kty": "RSA", "n": "1", "e": "AQAB"}
        b = {"kid": "b", "kty": "RSA", "n": "2", "e": "AQAB"}
        self.assertEqual(drill.keys_of({"keys": [a, b]}), drill.keys_of({"keys": [b, a]}))
        self.assertNotEqual(drill.keys_of({"keys": [a]}), drill.keys_of({"keys": [a, b]}))


class Version(unittest.TestCase):
    def test_the_drill_uses_productions_version(self):
        sh = (ROOT / "deploy/deployer/drill.sh").read_text()
        tf = (ROOT / "infra/database.tf").read_text()
        drill_version = re.search(r'^DB_VERSION="([^"]+)"', sh, re.M).group(1)
        production = re.search(r'^\s*db_version\s*=\s*"([^"]+)"', tf, re.M).group(1)
        self.assertEqual(drill_version, production)


if __name__ == "__main__":
    unittest.main()
