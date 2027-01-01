"""Tests plan.py: python3 -m unittest discover -s deploy/deployer -p 'test_*.py'"""

import copy
import unittest

from plan import check, images, order

R = "ghcr.io/mk-imagine"
IMG = {n: f"{R}/namuroh-{n}@sha256:{c * 64}" for n, c in [("whoami", "1"), ("migrate", "2"), ("redis", "3")]}
RELEASE = {"commit": "a" * 40, "images": IMG}
D = "/run/namuroh/secrets"

GOOD = {
    "name": "namuroh",
    "networks": {"default": {"name": "namuroh_default", "ipam": {}}},
    "volumes": {"redis-data": {"name": "namuroh_redis-data"}},
    "secrets": {"svc_whoami_app_password": {"name": "namuroh_svc_whoami_app_password", "file": f"{D}/svc_whoami_app_password"}},
    "services": {
        "migrate": {"image": IMG["migrate"], "profiles": ["deploy"], "command": ["apply", "/migrations"],
                    "networks": {"default": None}},
        "redis": {"image": IMG["redis"], "volumes": [{"type": "volume", "source": "redis-data", "target": "/data", "volume": {}}],
                  "networks": {"default": None}, "healthcheck": {"test": ["CMD", "true"]}},
        "whoami": {"image": IMG["whoami"], "environment": {"DB_PASSWORD_FILE": "/run/secrets/svc_whoami_app_password"},
                   "secrets": [{"source": "svc_whoami_app_password", "target": "/run/secrets/svc_whoami_app_password"}],
                   "depends_on": {"redis": {"condition": "service_healthy", "required": True}},
                   "ports": [{"mode": "ingress", "target": 8080, "published": "8080", "protocol": "tcp"}],
                   "tmpfs": ["/tmp"], "read_only": True, "cap_drop": ["ALL"], "logging": {"driver": "local"},
                   "security_opt": ["no-new-privileges:true"],
                   "networks": {"default": None}},
    },
}


def refused(mutate) -> list[str]:
    c = copy.deepcopy(GOOD)
    mutate(c)
    problems, _ = check(c, RELEASE, D)
    return problems


def with_version(c, hand_value=True):
    """migrate gets the dump password's version (#169), and its value too
    unless told not to."""
    for name in ("db-backup-dump", "db-backup-dump.version"):
        c["secrets"][name] = {"name": f"namuroh_{name}", "file": f"{D}/{name}"}
    c["services"]["migrate"]["secrets"] = [{"source": n, "target": f"/run/secrets/{n}"} for n in
                                           (["db-backup-dump"] if hand_value else []) + ["db-backup-dump.version"]]


class Check(unittest.TestCase):
    def test_a_secrets_version_passes_with_its_value(self):  # 169
        c = copy.deepcopy(GOOD)
        with_version(c)
        problems, plan = check(c, RELEASE, D)
        self.assertEqual(problems, [])
        self.assertEqual(plan["secrets"], ["db-backup-dump", "db-backup-dump.version", "svc_whoami_app_password"])

    def test_a_secrets_version_without_its_value_is_refused(self):  # 169
        self.assertEqual(refused(lambda c: with_version(c, hand_value=False)),
                         ["secret db-backup-dump.version: db-backup-dump's version, so db-backup-dump must be"
                          " handed over too"])

    def test_the_deployers_own_secrets_version_is_refused(self):
        def mutate(c):
            n = "deployer-registry-token.version"
            c["secrets"][n] = {"name": n, "file": f"{D}/{n}"}
        self.assertTrue(any("not a name a service may have" in p for p in refused(mutate)))

    def test_ordinary_settings_pass_and_plan_the_deploy(self):
        problems, plan = check(GOOD, RELEASE, D)
        self.assertEqual(problems, [])
        self.assertEqual(plan, {"secrets": ["svc_whoami_app_password"], "services": ["redis", "whoami"],
                                "steps": ["migrate"], "networks": ["namuroh_default"], "ways_out": []})

    def test_an_internal_network_and_a_shared_read_only_volume_pass(self):
        # ADR 0019: the renderer on an internal network with one service,
        # writing a volume another service mounts read-only. Every network
        # is in the plan, so the metadata probe runs on each.
        c = copy.deepcopy(GOOD)
        c["networks"]["render"] = {"name": "namuroh_render", "internal": True, "ipam": {}}
        c["volumes"]["published"] = {"name": "namuroh_published"}
        c["services"]["whoami"]["networks"] = {"default": None, "render": None}
        c["services"]["whoami"]["volumes"] = [{"type": "volume", "source": "published", "target": "/srv/_published",
                                               "read_only": True, "volume": {}}]
        c["services"]["redis"]["volumes"].append({"type": "volume", "source": "published", "target": "/published", "volume": {}})
        problems, plan = check(c, RELEASE, D)
        self.assertEqual(problems, [])
        self.assertEqual(plan["networks"], ["namuroh_default", "namuroh_render"])

    def test_the_ways_out_are_in_the_plan(self):
        # ADR 0021, "Egress": the deployer checks that these reach port 443,
        # and that no other network does.
        c = copy.deepcopy(GOOD)
        c["networks"].update({
            "exit": {"name": "namuroh_exit", "ipam": {"config": [{"subnet": "10.90.0.16/28"}]}},
            "front": {"name": "namuroh_front", "ipam": {"config": [{"subnet": "10.90.0.0/28"}]}},
            "whoami-out": {"name": "namuroh_whoami-out", "internal": True, "ipam": {}}})
        c["services"]["whoami"]["networks"] = {"default": None, "front": {"gw_priority": 1}}
        problems, plan = check(c, RELEASE, D)
        self.assertEqual(problems, [])
        self.assertEqual(plan["ways_out"], ["namuroh_exit", "namuroh_front"])
        self.assertEqual(plan["networks"], ["namuroh_default", "namuroh_exit", "namuroh_front", "namuroh_whoami-out"])

    def test_refusals(self):
        w = lambda c: c["services"]["whoami"]  # noqa: E731
        cases = {
            "privileged": lambda c: w(c).update(privileged=True),
            "cap_add": lambda c: w(c).update(cap_add=["NET_ADMIN"]),
            "devices": lambda c: w(c).update(devices=["/dev/sda:/dev/sda"]),
            "network_mode": lambda c: w(c).update(network_mode="host"),
            "pid": lambda c: w(c).update(pid="host"),
            "ipc": lambda c: w(c).update(ipc="host"),
            "userns_mode": lambda c: w(c).update(userns_mode="host"),
            "security_opt": lambda c: w(c).update(security_opt=["seccomp=unconfined"]),
            # Only no-new-privileges:true (#251), beside the others or not.
            "a seccomp profile beside no-new-privileges": lambda c: w(c)["security_opt"].append("seccomp=unconfined"),
            "apparmor unconfined": lambda c: w(c).update(security_opt=["apparmor=unconfined"]),
            "labels off": lambda c: w(c).update(security_opt=["label=disable"]),
            "label:disable, the older form": lambda c: w(c).update(security_opt=["label:disable"]),
            "systempaths unconfined": lambda c: w(c).update(security_opt=["systempaths=unconfined"]),
            "no-new-privileges off": lambda c: w(c).update(security_opt=["no-new-privileges:false"]),
            "no-new-privileges in another form": lambda c: w(c).update(security_opt=["no-new-privileges=false"]),
            "sysctls": lambda c: w(c).update(sysctls={"net.ipv4.ip_forward": "1"}),
            "volumes_from": lambda c: w(c).update(volumes_from=["redis"]),
            "a bind mount": lambda c: w(c).update(volumes=[{"type": "bind", "source": "/", "target": "/host"}]),
            "the Docker socket": lambda c: w(c).update(volumes=[{"type": "bind", "source": "/var/run/docker.sock", "target": "/s"}]),
            "an undeclared volume": lambda c: w(c).update(volumes=[{"type": "volume", "source": "other", "target": "/x"}]),
            "a bind-propagation option": lambda c: c["services"]["redis"]["volumes"][0].update(bind={"propagation": "rshared"}),
            "a volume driver": lambda c: c["volumes"]["redis-data"].update(driver="local", driver_opts={"type": "none", "o": "bind", "device": "/"}),
            "an external volume": lambda c: c["volumes"]["redis-data"].update(external=True),
            "an external network": lambda c: c["networks"]["default"].update(external=True),
            "a network driver": lambda c: c["networks"]["default"].update(driver="macvlan"),
            "another network": lambda c: w(c).update(networks={"evil": None}),
            "an image the record doesn't list": lambda c: w(c).update(image="docker.io/library/alpine:3"),
            "a tag for a listed image": lambda c: w(c).update(image=f"{R}/namuroh-whoami:main"),
            "a secret outside the folder": lambda c: c["secrets"]["svc_whoami_app_password"].update(file="/etc/shadow"),
            "the deployer's own secret": lambda c: (c["secrets"].update({"deployer-registry-token": {"file": f"{D}/deployer-registry-token"}}),
                                                    w(c)["secrets"].append({"source": "deployer-registry-token"})),
            "a secret name with odd characters": lambda c: c["secrets"].update({"../x": {"file": f"{D}/../x"}}),
            "a secret elsewhere in the container": lambda c: w(c)["secrets"][0].update(target="/etc/passwd"),
            "an undeclared secret": lambda c: w(c)["secrets"].append({"source": "nope"}),
            "a secret's ownership": lambda c: w(c)["secrets"][0].update(uid="0"),
            "configs": lambda c: c.update(configs={"x": {"file": "/etc/shadow"}}),
            "a logging driver": lambda c: w(c).update(logging={"driver": "syslog", "options": {"syslog-address": "udp://x:514"}}),
            "deploy.placement": lambda c: w(c).update(deploy={"placement": {}}),
            "build": lambda c: w(c).update(build={"context": "."}),
            "a depends_on that isn't a service": lambda c: w(c).update(depends_on={"db": {}}),
        }
        for why, mutate in cases.items():
            with self.subTest(why):
                self.assertTrue(refused(mutate), f"not refused: {why}")

    def test_no_services(self):
        self.assertIn("no services", refused(lambda c: c.update(services={})))


class Order(unittest.TestCase):
    def test_each_after_its_dependencies_visiting_by_name(self):
        s = {"gateway": {"depends_on": {"redis": {}, "proxy": {}}}, "redis": {}, "proxy": {}, "whoami": {},
             "keycloak": {}}
        self.assertEqual(order(s), ["proxy", "redis", "gateway", "keycloak", "whoami"])



class Images(unittest.TestCase):
    def test_each_listed_image_must_be_its_own_repository_by_digest(self):
        self.assertEqual(images(RELEASE, R), ([], sorted(IMG.items())))
        for why, bad in {
            "a tag": {"whoami": f"{R}/namuroh-whoami:main"},
            "another registry": {"whoami": "evil.example/namuroh-whoami@sha256:" + "1" * 64},
            "another image's repository": {"whoami": IMG["migrate"]},
            "an odd name": {"Who Ami": f"{R}/namuroh-Who Ami@sha256:" + "1" * 64},
            "nothing": {},
        }.items():
            with self.subTest(why):
                self.assertTrue(images({"images": bad}, R)[0])


if __name__ == "__main__":
    unittest.main()