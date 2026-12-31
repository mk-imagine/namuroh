"""Tests hardening.py: python3 -m unittest discover -s deploy/deployer -p 'test_*.py'"""

import copy
import unittest

from hardening import EXCEPTIONS, LOCAL, RELEASE, REQUIRED, SECRETS, check

LOCKED = {"read_only": True, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"]}


def svc(**extra):
    return {**copy.deepcopy(LOCKED), **extra}


def takes(*names):
    """A service's secrets, as `docker compose config` renders them."""
    return [{"source": n, "target": f"/run/secrets/{n}"} for n in names]


GOOD = {
    RELEASE: {"services": {
        "migrate": svc(image="migrate", profiles=["deploy"], secrets=takes(
            "db-admin", "db-svc-whoami-owner", "db-svc-whoami-runtime", "db-svc-keycloak-owner",
            "db-svc-keycloak-runtime")),
        "keycloak-owner": svc(image="keycloak", profiles=["deploy"],
                              secrets=takes("db-svc-keycloak-owner", "keycloak-bootstrap-admin")),
        "keycloak-config": svc(image="keycloak-config", profiles=["deploy"],
                               secrets=takes("keycloak-bootstrap-admin", "keycloak-client-gateway")),
        "whoami": svc(image="whoami", secrets=takes("db-svc-whoami-runtime")),
        "redis": svc(image="redis", tmpfs=["/tmp"], secrets=takes("redis-gateway")),
        "keycloak": svc(image="keycloak", tmpfs=["/tmp", "/opt/keycloak/data"], mem_limit="1468006400",
                        secrets=takes("db-svc-keycloak-runtime")),
        "gateway": svc(image="gateway", secrets=takes("keycloak-client-gateway", "redis-gateway"), environment={
            "PUBLIC_URL": "https://namuroh.com", "SERVICES": "a=a@http://a:8080", "PUBLIC_READS": "a=/x,a=/x/*"}),
    }},
    LOCAL: {"services": {
        "db": {"image": "oracle"},
        # The local stack names its secrets its own way; only production's
        # are checked.
        "whoami": svc(build={"context": "services/whoami"}, secrets=takes("svc_whoami_app_password")),
        "redis": svc(build={"context": "services/redis"}, tmpfs=["/tmp"]),
        # A list's order doesn't matter.
        "keycloak": svc(build={"context": "services/keycloak"}, tmpfs=["/opt/keycloak/data", "/tmp"],
                        mem_limit="1468006400"),
        "gateway": svc(build={"context": "services/gateway"}, environment={
            "PUBLIC_URL": "https://namuroh.test", "SERVICES": "a=a@http://a:8080", "PUBLIC_READS": "a=/x,a=/x/*"}),
        "quakes-feed": svc(build={"context": "tools/migrate"}),
    }},
}


def problems(mutate=None):
    c = copy.deepcopy(GOOD)
    if mutate:
        mutate(c)
    return check(c)


def rel(c, name):
    return c[RELEASE]["services"][name]


def loc(c, name):
    return c[LOCAL]["services"][name]


class Hardening(unittest.TestCase):
    def test_locked_down_services_and_the_local_database_pass(self):
        self.assertEqual(problems(), [])

    def test_a_service_without_read_only_fails(self):
        # The issue's mutation: one service's read_only removed, in production's file.
        self.assertEqual(problems(lambda c: rel(c, "whoami").pop("read_only")),
                         [f"{RELEASE}: service whoami: read_only isn't true: give what it writes a tmpfs, or a named"
                          " volume; or excuse it in hardening.py's EXCEPTIONS, with the reason",
                          f"service whoami: read_only is null in {RELEASE} but true in {LOCAL}: the local stack's"
                          " tests must run production's settings"])

    def test_each_missing_setting_fails_in_either_file(self):
        cases = {
            "read_only false": lambda s: s.update(read_only=False),
            "read_only as a string": lambda s: s.update(read_only="true"),
            "no cap_drop": lambda s: s.pop("cap_drop"),
            "cap_drop of one capability": lambda s: s.update(cap_drop=["NET_RAW"]),
            "no security_opt": lambda s: s.pop("security_opt"),
            "another security_opt": lambda s: s.update(security_opt=["no-new-privileges:false"]),
        }
        for why, mutate in cases.items():
            for name, file in ((RELEASE, "redis"), (LOCAL, "quakes-feed")):
                with self.subTest(why, file=name):
                    found = problems(lambda c: mutate(c[name]["services"][file]))
                    self.assertTrue(any(p.startswith(f"{name}: service {file}: ") for p in found), found)

    def test_a_new_service_starts_locked_down_or_fails(self):
        found = problems(lambda c: rel(c, "whoami").clear() or rel(c, "whoami").update(image="whoami"))
        for setting in REQUIRED:
            self.assertTrue(any(f"service whoami: {setting}" in p for p in found), (setting, found))

    def test_production_and_the_local_stack_must_agree(self):
        cases = {
            "another tmpfs locally": lambda c: loc(c, "redis").update(tmpfs=["/tmp", "/var/tmp"]),
            "no tmpfs in production": lambda c: rel(c, "keycloak").pop("tmpfs"),
            "a tmpfs only locally": lambda c: loc(c, "whoami").update(tmpfs=["/tmp"]),
            "a memory limit only locally": lambda c: loc(c, "whoami").update(mem_limit="268435456"),
            "a memory limit only in production": lambda c: loc(c, "keycloak").pop("mem_limit"),
            "another memory limit locally": lambda c: loc(c, "keycloak").update(mem_limit="268435456"),
            "a wider public read in production": lambda c: rel(c, "gateway")["environment"].update(PUBLIC_READS="a=/x,a=/x/*,a=/x/*/*"),
            "no public reads in production": lambda c: rel(c, "gateway")["environment"].pop("PUBLIC_READS"),
            "a service only locally": lambda c: loc(c, "gateway")["environment"].update(SERVICES="a=a@http://a:8080,b=b@http://b:8080"),
        }
        for why, mutate in cases.items():
            with self.subTest(why):
                found = problems(mutate)
                self.assertTrue(found and all("the local stack's tests must run production's settings" in p
                                              for p in found), found)

    def test_an_exception_excuses_its_service_in_its_own_file_alone(self):
        # The local database's exception doesn't carry over to production.
        found = problems(lambda c: c[RELEASE]["services"].update(db={"image": "oracle"}))
        self.assertEqual(sorted({p.split(":")[0] for p in found}), [RELEASE], found)
        for setting in REQUIRED:
            self.assertTrue(any(p.startswith(f"{RELEASE}: service db: {setting}") for p in found), (setting, found))

    def test_a_stale_exception_fails(self):
        cases = {
            "the service is gone": (lambda c: c[LOCAL]["services"].pop("db"),
                                    f"{LOCAL}: hardening.py excuses service db, which the file doesn't have"),
            "the service sets it after all": (lambda c: loc(c, "db").update(read_only=True),
                                              f"{LOCAL}: service db sets read_only: remove its exception in"
                                              " hardening.py"),
        }
        for why, (mutate, expected) in cases.items():
            with self.subTest(why):
                self.assertIn(expected, problems(mutate))

    def test_a_service_takes_only_its_own_runtime_secret(self):
        # (the service, what it takes, the secret refused)
        cases = {
            "its schema owner's": ("whoami", ["db-svc-whoami-owner"], "db-svc-whoami-owner"),
            "its schema owner's beside its own": (
                "whoami", ["db-svc-whoami-runtime", "db-svc-whoami-owner"], "db-svc-whoami-owner"),
            "another service's runtime secret": ("whoami", ["db-svc-keycloak-runtime"], "db-svc-keycloak-runtime"),
            "the admin's": ("whoami", ["db-svc-whoami-runtime", "db-admin"], "db-admin"),
            "a secret that isn't a database's": ("whoami", ["db-svc-whoami-runtime", "redis-gateway"], "redis-gateway"),
            "beside what its exception names": (
                "gateway", ["keycloak-client-gateway", "redis-gateway", "db-svc-whoami-runtime"],
                "db-svc-whoami-runtime"),
            "a one-off job's, beside what its exception names": (
                "keycloak-owner", ["db-svc-keycloak-owner", "keycloak-bootstrap-admin", "db-svc-whoami-owner"],
                "db-svc-whoami-owner"),
        }
        for why, (name, taken, refused) in cases.items():
            with self.subTest(why):
                self.assertEqual(
                    problems(lambda c: rel(c, name).update(secrets=takes(*taken))),
                    [f"{RELEASE}: service {name} takes secret {refused}: a service takes only its own runtime secret,"
                     f" db-svc-{name}-runtime; or name it in hardening.py's SECRETS, with the reason"])

    def test_a_new_service_needs_no_entry_for_its_own_runtime_secret(self):
        def add(c, *names):
            c[RELEASE]["services"]["notes"] = svc(image="notes", secrets=takes(*names))
        self.assertEqual(problems(lambda c: add(c)), [])
        self.assertEqual(problems(lambda c: add(c, "db-svc-notes-runtime")), [])
        found = problems(lambda c: add(c, "db-svc-notes-owner"))
        self.assertEqual(len(found), 1, found)
        self.assertIn("service notes takes secret db-svc-notes-owner", found[0])

    def test_only_a_one_off_job_may_take_another_database_secret(self):
        # Whatever SECRETS says: a service that keeps running never may.
        c = copy.deepcopy(GOOD)
        rel(c, "whoami")["secrets"] = takes("db-svc-whoami-runtime", "db-svc-whoami-owner")
        excused = {**SECRETS, "whoami": (("db-svc-whoami-owner",), "a reason that isn't enough")}
        self.assertEqual(check(c, secrets=excused),
                         [f"{RELEASE}: service whoami takes secret db-svc-whoami-owner, which only a one-off job"
                          " (profile deploy) may"])
        found = problems(lambda c: rel(c, "keycloak-owner").pop("profiles"))
        self.assertEqual(found, [f"{RELEASE}: service keycloak-owner takes secret db-svc-keycloak-owner, which only"
                                 " a one-off job (profile deploy) may"])

    def test_a_stale_secret_exception_fails(self):
        cases = {
            "the service is gone": (lambda c: c[RELEASE]["services"].pop("redis"),
                                    f"{RELEASE}: hardening.py's SECRETS names service redis, which the file doesn't"
                                    " have"),
            "the service takes it no more": (
                lambda c: rel(c, "gateway").update(secrets=takes("redis-gateway")),
                f"{RELEASE}: service gateway takes no secret keycloak-client-gateway: remove it from hardening.py's"
                " SECRETS"),
            "nothing its pattern matches": (
                lambda c: rel(c, "migrate").pop("secrets"),
                f"{RELEASE}: service migrate takes no secret db-*: remove it from hardening.py's SECRETS"),
        }
        for why, (mutate, expected) in cases.items():
            with self.subTest(why):
                self.assertEqual(problems(mutate), [expected])

    def test_each_secret_exception_gives_a_reason(self):
        for name, (secrets, why) in SECRETS.items():
            with self.subTest(service=name):
                self.assertTrue(secrets)
                self.assertGreater(len(why.split()), 5, "say why")

    def test_each_exception_gives_a_reason_and_names_required_settings(self):
        for name, services in EXCEPTIONS.items():
            self.assertIn(name, (RELEASE, LOCAL))
            for svc_name, (settings, why) in services.items():
                with self.subTest(file=name, service=svc_name):
                    self.assertTrue(settings and settings <= set(REQUIRED), settings)
                    self.assertGreater(len(why.split()), 5, "say why")


if __name__ == "__main__":
    unittest.main()
