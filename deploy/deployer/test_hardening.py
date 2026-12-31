"""Tests hardening.py: python3 -m unittest discover -s deploy/deployer -p 'test_*.py'"""

import copy
import unittest

from hardening import EXCEPTIONS, LOCAL, RELEASE, REQUIRED, check

LOCKED = {"read_only": True, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"]}


def svc(**extra):
    return {**copy.deepcopy(LOCKED), **extra}


GOOD = {
    RELEASE: {"services": {
        "whoami": svc(image="whoami"),
        "redis": svc(image="redis", tmpfs=["/tmp"]),
        "keycloak": svc(image="keycloak", tmpfs=["/tmp", "/opt/keycloak/data"]),
        "gateway": svc(image="gateway", environment={
            "PUBLIC_URL": "https://namuroh.com", "SERVICES": "a=a@http://a:8080", "PUBLIC_READS": "a=/x,a=/x/*"}),
    }},
    LOCAL: {"services": {
        "db": {"image": "oracle"},
        "whoami": svc(build={"context": "services/whoami"}),
        "redis": svc(build={"context": "services/redis"}, tmpfs=["/tmp"]),
        # A list's order doesn't matter.
        "keycloak": svc(build={"context": "services/keycloak"}, tmpfs=["/opt/keycloak/data", "/tmp"]),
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

    def test_each_exception_gives_a_reason_and_names_required_settings(self):
        for name, services in EXCEPTIONS.items():
            self.assertIn(name, (RELEASE, LOCAL))
            for svc_name, (settings, why) in services.items():
                with self.subTest(file=name, service=svc_name):
                    self.assertTrue(settings and settings <= set(REQUIRED), settings)
                    self.assertGreater(len(why.split()), 5, "say why")


if __name__ == "__main__":
    unittest.main()
