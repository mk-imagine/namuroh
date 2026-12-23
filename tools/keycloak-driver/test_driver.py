"""driver.py's tests, offline: a fake fetch stands in for GitHub and Central."""

import hashlib
import unittest

import driver

DIGEST = "b" * 64


def dockerfile(tag="26.8.2", version="23.26.0.0.0", sums=("1" * 64, "2" * 64)):
    return f"""FROM quay.io/keycloak/keycloak:{tag}@sha256:{DIGEST}

ADD --chown=keycloak:keycloak --chmod=644 \\
    --checksum=sha256:{sums[0]} \\
    https://repo1.maven.org/maven2/com/oracle/database/jdbc/ojdbc17/{version}/ojdbc17-{version}.jar \\
    /opt/keycloak/providers/ojdbc17.jar
ADD --chown=keycloak:keycloak --chmod=644 \\
    --checksum=sha256:{sums[1]} \\
    https://repo1.maven.org/maven2/com/oracle/database/nls/orai18n/{version}/orai18n-{version}.jar \\
    /opt/keycloak/providers/orai18n.jar
"""


JARS = {"ojdbc17": b"ojdbc jar bytes", "orai18n": b"orai18n jar bytes"}


def central(version, jars=JARS, published=None):
    """Central's files for one version: each jar and its .sha256."""
    files = {}
    for artifact, body in jars.items():
        base = f"{driver.CENTRAL}/{driver.ARTIFACTS[artifact]}/{version}/{artifact}-{version}.jar"
        files[base] = body
        files[base + ".sha256"] = ((published or {}).get(artifact) or hashlib.sha256(body).hexdigest()).encode()
    return files


def fake(files):
    def get(url):
        if url not in files:
            raise OSError(f"404 {url}")
        return files[url]

    return get


def pom(tag, version):
    return {driver.POM.format(tag=tag): f"<x><oracle-jdbc.version>{version}</oracle-jdbc.version></x>".encode()}


class Check(unittest.TestCase):
    def test_other_stages_are_fine(self):
        text = "FROM debian:13@sha256:" + "c" * 64 + " AS other\n" + dockerfile(version="23.26.2.0.0")
        self.assertEqual(driver.check(text, fake(pom("26.8.2", "23.26.2.0.0"))), [])

    def test_matching(self):
        self.assertEqual(driver.check(dockerfile(version="23.26.2.0.0"), fake(pom("26.8.2", "23.26.2.0.0"))), [])

    def test_differing(self):
        problems = driver.check(dockerfile(version="23.26.0.0.0"), fake(pom("26.8.2", "23.26.2.0.0")))
        self.assertEqual(len(problems), 2)
        self.assertIn("names 23.26.2.0.0", problems[0])


class Update(unittest.TestCase):
    def test_rewrites_both_lines(self):
        files = {**pom("26.8.2", "23.26.2.0.0"), **central("23.26.2.0.0")}
        new, version = driver.update(dockerfile(version="23.26.0.0.0"), fake(files))
        self.assertEqual(version, "23.26.2.0.0")
        want = dockerfile(version="23.26.2.0.0", sums=tuple(hashlib.sha256(JARS[a]).hexdigest() for a in JARS))
        self.assertEqual(new, want)
        self.assertEqual(driver.check(new, fake(files)), [])

    def test_nothing_to_do(self):
        text = dockerfile(version="23.26.2.0.0")
        self.assertEqual(driver.update(text, fake(pom("26.8.2", "23.26.2.0.0")))[0], text)

    def test_refuses_a_jar_that_doesnt_match_its_checksum(self):
        files = {**pom("26.8.2", "23.26.2.0.0"), **central("23.26.2.0.0", published={"ojdbc17": "0" * 64})}
        with self.assertRaisesRegex(driver.DriverError, "jar's SHA-256"):
            driver.update(dockerfile(), fake(files))

    def test_refuses_a_jar_without_a_published_sha256(self):
        files = {**pom("26.8.2", "23.26.2.0.0"), **central("23.26.2.0.0")}
        del files[f"{driver.CENTRAL}/{driver.ARTIFACTS['orai18n']}/23.26.2.0.0/orai18n-23.26.2.0.0.jar.sha256"]
        with self.assertRaisesRegex(driver.DriverError, "publishes no SHA-256"):
            driver.update(dockerfile(), fake(files))


class Untrusted(unittest.TestCase):
    """On a Dependabot PR the Dockerfile is untrusted text (ADR 0016, guard 2)."""

    def test_odd_tags_refused_before_any_fetch(self):
        def get(url):
            raise AssertionError(f"fetched {url}")

        for tag in ["latest", "26.8.2/../../x", "26.8", "1.2.3;rm", "26.8.2-", "26.8.2-x",
                    "26.8.2-1-2", "26.8.2-1234", "26.8.2-4/../x", "-4"]:
            with self.subTest(tag=tag), self.assertRaises(driver.DriverError):
                driver.check(dockerfile(tag=tag), get)

    def test_rebuild_tag_reads_its_release(self):
        """quay.io's rebuild 26.8.2-4 is 26.8.2 on a newer base: its pom is 26.8.2's,
        and nothing else is fetched from the tag."""
        fetched = []
        files = pom("26.8.2", "23.26.2.0.0")

        def get(url):
            fetched.append(url)
            return files[url]

        self.assertEqual(driver.check(dockerfile(tag="26.8.2-4", version="23.26.2.0.0"), get), [])
        self.assertEqual(fetched, [driver.POM.format(tag="26.8.2")])
        problems = driver.check(dockerfile(tag="26.8.2-4", version="23.26.0.0.0"), fake(files))
        self.assertEqual(len(problems), 2)

    def test_odd_driver_versions_refused(self):
        text = dockerfile().replace("ojdbc17-23.26.0.0.0.jar", "ojdbc17-23.26.0.0.1.jar")
        with self.assertRaisesRegex(driver.DriverError, "no clear version"):
            driver.read(text)

    def test_odd_named_version_refused(self):
        with self.assertRaisesRegex(driver.DriverError, "no clear"):
            driver.named_version("26.8.2", fake(pom("26.8.2", "23.26.2.0.0$(x)")))

    def test_structure_required(self):
        two_keycloaks = dockerfile() + f"FROM quay.io/keycloak/keycloak:26.8.1@sha256:{DIGEST}\n"
        for broken in [two_keycloaks,
                       dockerfile().replace("orai18n", "other")]:
            with self.subTest(), self.assertRaises(driver.DriverError):
                driver.read(broken)


if __name__ == "__main__":
    unittest.main()
