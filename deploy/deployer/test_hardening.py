"""Tests hardening.py: python3 -m unittest discover -s deploy/deployer -p 'test_*.py'"""

import copy
import subprocess
import unittest
from pathlib import Path

import plan
from hardening import EXCEPTIONS, LOCAL, RELEASE, REQUIRED, SECRETS, WAYS_OUT, WAYS_OUT_RANGE, check

LOCKED = {"read_only": True, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"]}


def svc(**extra):
    return {**copy.deepcopy(LOCKED), **extra}


def takes(*names):
    """A service's secrets, as `docker compose config` renders them."""
    return [{"source": n, "target": f"/run/secrets/{n}"} for n in names]


def on(*names, **options):
    """A service's networks, as `docker compose config` renders them."""
    return {**{n: None for n in names}, **options}


def feeds(**extra):
    """The services that fetch, and their egress proxies, as both files have them."""
    out = {}
    for x in ("quakes", "lottery"):
        out[x] = svc(environment={"FEED_URL": f"http://{x}-egress:8080/{x}.json"}, networks=on("default", f"{x}-out"))
        out[f"{x}-egress"] = svc(environment={"UPSTREAM": f"{x}.example", "PATHS": f"/{x}.json", **extra},
                                 tmpfs=["/data"], networks=on(f"{x}-out", "exit"))
    return out


def networks(**ways_out):
    return {"default": {"ipam": {}}, "quakes-out": {"internal": True, "ipam": {}},
            "lottery-out": {"internal": True, "ipam": {}}, **ways_out}


def pinned(subnet):
    return {"ipam": {"config": [{"subnet": subnet}]}}


GOOD = {
    RELEASE: {"networks": networks(front=pinned("10.90.0.0/28"), exit=pinned("10.90.0.16/28")), "services": {
        **feeds(),
        "proxy": svc(image="proxy", tmpfs=["/config"],
                     networks={"default": {"aliases": ["namuroh.com"]}, "front": {"gw_priority": 1}}),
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
    LOCAL: {"networks": networks(exit={"internal": True, "ipam": {}}), "services": {
        **feeds(SCHEME="http", UPSTREAM="stand-in:9100"),
        "proxy": svc(build={"context": "services/proxy"}, tmpfs=["/config"], networks=on("default")),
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
            "another feed in production": lambda c: rel(c, "quakes")["environment"].update(
                FEED_URL="http://quakes-egress:8080/other.json"),
            "a path only in production": lambda c: rel(c, "lottery-egress")["environment"].update(
                PATHS="/lottery.json /other.json"),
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

    def test_only_the_named_services_join_a_way_out(self):
        for name in ("whoami", "quakes", "gateway"):
            for net in WAYS_OUT:
                with self.subTest(service=name, network=net):
                    self.assertEqual(
                        problems(lambda c: rel(c, name).setdefault("networks", {}).update({net: None})),
                        [f"{RELEASE}: service {name} is on {net}, a way out of the VM: a service reaches outside through"
                         " an egress proxy of its own; or name it in hardening.py's WAYS_OUT, with the reason"])

    def test_a_stale_way_out_fails(self):
        found = problems(lambda c: rel(c, "proxy")["networks"].pop("front"))
        self.assertEqual(found, [f"{RELEASE}: service proxy isn't on front: remove it from hardening.py's WAYS_OUT"])

    def test_the_front_doors_way_out_is_its_first(self):
        # Otherwise Docker sends what it asks for outside by `default`, and
        # the first thing to fail is a certificate's renewal.
        wanted = (f"{RELEASE}: service proxy: front needs the highest gw_priority of its networks, or its way out may"
                  " be another")
        cases = {
            "no priority": lambda c: rel(c, "proxy")["networks"].update(front=None),
            "the other way round": lambda c: rel(c, "proxy")["networks"].update(
                default={"gw_priority": 1}, front={"gw_priority": 0}),
            "the same on both": lambda c: rel(c, "proxy")["networks"].update(default={"gw_priority": 1}),
        }
        for why, mutate in cases.items():
            with self.subTest(why):
                self.assertEqual(problems(mutate), [wanted])

    def test_the_ways_out_are_where_the_firewall_looks(self):
        def nets(c):
            return c[RELEASE]["networks"]
        for why, options in {"no subnet": {"ipam": {}}, "another range": pinned("10.91.0.0/28"),
                             "wider than the range": pinned("10.90.0.0/16"), "gone": None}.items():
            with self.subTest(why):
                self.assertEqual(problems(lambda c: nets(c).update(exit=options)),
                                 [f"{RELEASE}: network exit must have its subnet set, within 10.90.0.0/24, which the"
                                  " VM's firewall lets out (infra/host/metadata-block.sh)"])
        for subnet in ("10.90.0.32/28", "10.90.0.0/16"):
            with self.subTest("an ordinary network there", subnet=subnet):
                self.assertEqual(problems(lambda c: nets(c).update(default=pinned(subnet))),
                                 [f"{RELEASE}: network default is within 10.90.0.0/24, which the VM's firewall lets"
                                  " out: only exit and front may be"])

    def test_a_service_and_its_proxy_share_a_network_with_no_other(self):
        for file in (RELEASE, LOCAL):
            cases = {
                "another service joins": (
                    lambda c: c[file]["services"]["whoami"].update(networks=on("default", "lottery-out")),
                    f"{file}: network lottery-out must join lottery and lottery-egress, and nothing else, not"
                    " lottery, lottery-egress, whoami"),
                "the service isn't on it": (
                    lambda c: c[file]["services"]["quakes"].update(networks=on("default")),
                    f"{file}: network quakes-out must join quakes and quakes-egress, and nothing else, not"
                    " quakes-egress"),
                "not internal": (lambda c: c[file]["networks"]["quakes-out"].pop("internal"),
                                 f"{file}: network quakes-out must be internal"),
            }
            for why, (mutate, expected) in cases.items():
                with self.subTest(why, file=file):
                    self.assertIn(expected, problems(mutate))

    def test_the_deployer_and_the_firewall_know_the_same_ways_out(self):
        self.assertEqual(set(plan.WAYS_OUT), set(WAYS_OUT))
        rules = subprocess.run(["bash", str(Path(__file__).parents[2] / "infra/host/metadata-block.sh"), "--print"],
                               capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual([r for r in rules if " -s " in r],
                         [f"-A DOCKER-USER -s {WAYS_OUT_RANGE} -p tcp -m tcp --dport 443 -j RETURN"])

    def test_each_way_out_gives_a_reason(self):
        for net, services in WAYS_OUT.items():
            for name, why in services.items():
                with self.subTest(network=net, service=name):
                    self.assertGreater(len(why.split()), 5, "say why")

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
