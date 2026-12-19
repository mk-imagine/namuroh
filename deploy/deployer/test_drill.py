"""The restore drill's offline parts (ADR 0009, #51, #52): the fingerprint
comparison and one user's object grants, the import's expected errors,
the runner's settings and the secrets drill.sh reads for them, the token
and signing-key readers, the dump's password version and Vault's secret
bundle (#169), and the drill's database version against production's. The
rest needs a database and runs only on the VM (deploy/README.md, The
restore drill).
  python3 -m unittest discover -s deploy/deployer -p 'test_*.py'
"""

import base64
import json
import re
import tempfile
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


class ObjectGrants(unittest.TestCase):
    GRANTS = ["SVC_PAGES_APP|SVC_PAGES.PAGES|INSERT", "SVC_QUAKES_APP|SVC_QUAKES.QUAKES|SELECT",
              "SVC_QUAKES_APP|SVC_QUAKES.FEED_STATE|UPDATE", "SVC_QUAKES_APPX|SVC_QUAKES.QUAKES|SELECT"]

    def test_one_users_grants_alone_in_order(self):
        self.assertEqual(drill.object_grants({"object grants": self.GRANTS}, "SVC_QUAKES_APP"),
                         ["SVC_QUAKES_APP|SVC_QUAKES.FEED_STATE|UPDATE", "SVC_QUAKES_APP|SVC_QUAKES.QUAKES|SELECT"])

    def test_a_fingerprint_without_them_has_none(self):
        # A backup taken before _admin/038 has no "object grants" at all.
        self.assertEqual(drill.object_grants({}, "SVC_QUAKES_APP"), [])
        self.assertEqual(drill.object_grants({"object grants": self.GRANTS}, "SVC_NOBODY"), [])


class Restore(unittest.TestCase):
    USERS = ["SVC_WHOAMI", "SVC_WHOAMI_APP"]

    def test_only_ora_31684_for_each_dumped_user_is_expected(self):
        log = ('ORA-31684: Object type USER:"SVC_WHOAMI" already exists\n'
               'ORA-31684: Object type USER:"SVC_WHOAMI_APP" already exists\n'
               'Job "ADMIN"."SYS_IMPORT_FULL_01" completed with 2 error(s)\n')
        self.assertEqual(drill.unexpected_errors(log, self.USERS), [])

    def test_a_dumped_users_skipped_password_history_is_expected(self):
        # The drill's run on production, 2026-12-15: Autonomous Database also
        # skips each existing user's password history.
        log = ('ORA-31684: Object type USER:"SVC_WHOAMI" already exists\n'
               'ORA-31684: Object type USER:"SVC_WHOAMI_APP" already exists\n'
               'ORA-39111: Dependent object type PASSWORD_HISTORY:"SVC_WHOAMI_APP" skipped,'
               ' base object type USER:"SVC_WHOAMI_APP" already exists\n'
               'ORA-39111: Dependent object type PASSWORD_HISTORY:"SVC_WHOAMI" skipped,'
               ' base object type USER:"SVC_WHOAMI" already exists\n')
        self.assertEqual(drill.unexpected_errors(log, self.USERS), [])

    def test_another_skipped_dependent_is_unexpected(self):
        log = ('ORA-31684: Object type USER:"SVC_WHOAMI" already exists\n'
               'ORA-31684: Object type USER:"SVC_WHOAMI_APP" already exists\n'
               'ORA-39111: Dependent object type SYSTEM_GRANT:"SVC_WHOAMI" skipped,'
               ' base object type USER:"SVC_WHOAMI" already exists\n'
               'ORA-39111: Dependent object type PASSWORD_HISTORY:"SVC_OTHER" skipped,'
               ' base object type USER:"SVC_OTHER" already exists\n')
        got = drill.unexpected_errors(log, self.USERS)
        self.assertEqual(len(got), 2)
        self.assertIn("SYSTEM_GRANT", got[0])
        self.assertIn("SVC_OTHER", got[1])

    def test_any_other_error_is_unexpected(self):
        log = ('ORA-31684: Object type USER:"SVC_WHOAMI" already exists\n'
               'ORA-31684: Object type USER:"SVC_WHOAMI_APP" already exists\n'
               'ORA-39083: Object type TABLE:"SVC_WHOAMI"."NOTES" failed to create\n'
               'ORA-31684: Object type USER:"SVC_OTHER" already exists\n')
        got = drill.unexpected_errors(log, self.USERS)
        self.assertEqual([e[:9] for e in got], ["ORA-39083", "ORA-31684"])

    def test_a_user_the_admin_folder_did_not_make_is_named(self):
        log = 'ORA-31684: Object type USER:"SVC_WHOAMI" already exists\n'
        self.assertEqual(drill.unexpected_errors(log, self.USERS),
                         ["no ORA-31684 for SVC_WHOAMI_APP: the admin folder didn't make them"])

    def test_the_runner_gets_what_productions_migrate_service_does(self):
        """Every setting production's migrate service passes (deploy/release/
        compose.yaml), so every placeholder and owner password is there."""
        env = drill.runner_env(Path("/work"), "dsn")
        compose = (ROOT / "deploy/release/compose.yaml").read_text()
        service = compose[compose.index("\n  migrate:"):compose.index("\n  keycloak-owner:")]
        given = set(re.findall(r"^\s+((?:MIG_|ADMIN_|DB_)\w+):", service, re.M))
        self.assertEqual(given - {"ADMIN_USER"}, set(env) - {"PATH", "ADMIN_USER"})
        self.assertEqual(env["MIG_BACKUP_BUCKET_URI"], "none")
        self.assertEqual(env["MIG_BACKUP_JOB_ENABLED"], "FALSE")
        self.assertTrue(all(v.startswith("/work/secrets/") for k, v in env.items() if k.endswith("_FILE")))

    def test_drill_sh_reads_every_secret_the_runner_gets(self):
        """Each secret file runner_env names is one drill.sh reads from Vault,
        but for the ADMIN password it makes and the version beside the dump
        password's."""
        env = drill.runner_env(Path("/work"), "dsn")
        named = {Path(v).name for k, v in env.items() if k.endswith("_FILE")} - {"drill-admin", "db-backup-dump.version"}
        sh = (ROOT / "deploy/deployer/drill.sh").read_text()
        loop = re.search(r"^for s in (.*?); do$", sh, re.M | re.S).group(1)
        self.assertLessEqual(named, set(loop.replace("\\\n", " ").split()))


class DumpVersion(unittest.TestCase):  # 169
    def test_the_newest_dump_with_its_fingerprint(self):
        objects = {"namuroh-2026-12-14T11-30-00Z.dmp": 1, "namuroh-2026-12-14T11-30-00Z.json": 1,
                   "namuroh-2026-12-15T11-30-00Z.dmp": 2, "namuroh-2026-12-15T11-30-00Z.json": 2,
                   "namuroh-2026-12-15T11-30-00Z.version": 2,
                   "namuroh-2026-12-16T11-30-00Z.dmp": 3}  # no fingerprint yet
        self.assertEqual(drill.newest_dump(objects), "namuroh-2026-12-15T11-30-00Z.dmp")
        self.assertIsNone(drill.newest_dump({"namuroh-x.version": 1}))

    def test_a_label_is_a_version_number_alone(self):
        self.assertEqual(drill.version_of("3"), 3)
        self.assertEqual(drill.version_of("12\n"), 12)
        for bad in ("", "0", "v3", "3 4", "-1", "1.0"):
            with self.assertRaises(ValueError, msg=bad):
                drill.version_of(bad)

    def test_label_prints_the_version_or_nothing_for_an_unlabeled_dump(self):
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            (work / "out").mkdir()
            (work / "out" / "dump.json").write_text(json.dumps({"name": "n.dmp", "version": 4}))
            self.assertEqual(drill.label(work), "4")
            (work / "out" / "dump.json").write_text(json.dumps({"name": "n.dmp", "version": None}))
            self.assertEqual(drill.label(work), "")

    def test_a_bundle_gives_the_value_and_its_version_from_one_read(self):
        """Oracle's CLI's get-secret-bundle(-by-name) output, as it names its
        fields (the SDK's SecretBundle, dashed)."""
        bundle = {"data": {"secret-id": "ocid1.vaultsecret.oc1..x", "version-number": 7, "stages": ["CURRENT"],
                           "secret-bundle-content": {"content-type": "BASE64",
                                                     "content": base64.b64encode(b"Pw7abc").decode()}}}
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "dump-password"
            drill.read_bundle(json.dumps(bundle), out)
            self.assertEqual(out.read_bytes(), b"Pw7abc")
            self.assertEqual((Path(d) / "dump-password.version").read_text(), "7\n")

    def test_the_runner_gets_the_dump_passwords_version_too(self):
        env = drill.runner_env(Path("/work"), "dsn")
        self.assertEqual(env["MIG_BACKUP_DUMP_VERSION_FILE"], "/work/secrets/db-backup-dump.version")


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
