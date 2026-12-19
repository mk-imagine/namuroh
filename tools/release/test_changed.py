"""changed.py's choice of images, offline."""

import json
import re
import unittest
from pathlib import Path

import changed

IMAGES = json.loads(Path(changed.__file__).with_name("images.json").read_text())
ROOT = Path(changed.__file__).resolve().parents[2]


def names(files):
    return [i["name"] for i in changed.pick(IMAGES, files)]


class Pick(unittest.TestCase):
    def test_one_service(self):
        self.assertEqual(names(["services/gateway/src/web.rs"]), ["gateway"])

    def test_a_contract_rebuilds_its_service_and_the_app(self):
        # The app generates its types from each contract it calls (ADR 0018).
        self.assertEqual(names(["contracts/whoami/contract.json"]), ["whoami", "app", "app-render"])
        self.assertEqual(names(["contracts/pages/openapi.yaml"]), ["pages", "app", "app-render"])

    def test_the_app_and_its_renderer_together(self):
        # One build, two images (ADR 0019): they agree on components,
        # template and asset names only if released from the same commit.
        self.assertEqual(names(["services/app/src/app.tsx"]), ["app", "app-render"])
        self.assertEqual(names(["services/app/render/server.ts"]), ["app", "app-render"])
        by_name = {i["name"]: i for i in IMAGES}
        for key in ("context", "build_contexts", "paths"):
            self.assertEqual(by_name["app"][key], by_name["app-render"][key], key)

    def test_only_what_goes_into_quake_watchs_image(self):
        # Its paths are the files its build stage copies (#234): its tests,
        # test data, README and scripts change no image, so release none.
        for f in ["services/quakes/src/fetch.rs", "services/quakes/Cargo.lock", "services/quakes/gen/src/main.rs",
                  "services/quakes/feed.schema.json", "contracts/quakes/contract.json"]:
            self.assertEqual(names([f]), ["quakes"], f)
        for f in ["services/quakes/tests/db.rs", "services/quakes/testdata/2.5_day.sample.json",
                  "services/quakes/README.md", "services/quakes/test-db.sh"]:
            self.assertEqual(names([f]), [], f)

    def test_quake_watchs_paths_are_what_its_dockerfile_copies(self):
        # Every file its Dockerfile copies from the context is under one of
        # its paths, except the test stage's; and every path exists.
        root = Path(changed.__file__).resolve().parents[2]
        quakes = next(i for i in IMAGES if i["name"] == "quakes")
        for p in quakes["paths"]:
            self.assertTrue((root / p).exists(), p)
        for line in re.findall(r"(?m)^COPY\s+(?!--from)(.+)$", (root / "services/quakes/Dockerfile").read_text()):
            for src in line.split()[:-1]:
                path = "services/quakes/" + src
                if src in ("tests/", "testdata/"):
                    self.assertEqual(names([path + "x"]), [], src)
                else:
                    self.assertTrue(any(path.startswith(p) or p.startswith(path) for p in quakes["paths"]), src)

    def test_docs_and_ci_release_nothing(self):
        self.assertEqual(names(["docs/adr/0011-ci-and-releases.md", ".github/workflows/ci.yaml", "infra/network.tf"]), [])

    def test_no_prefix_confusion(self):
        self.assertEqual(names(["services/keycloak-config/Dockerfile"]), ["keycloak-config"])

    def test_everything_without_a_usable_before(self):
        self.assertEqual(len(changed.pick(IMAGES, None)), len(IMAGES))
        self.assertIsNone(changed.changed_files("0" * 40, "a" * 40))
        self.assertIsNone(changed.changed_files("not-a-sha", "a" * 40))

    def test_everything_when_the_list_changes(self):
        self.assertEqual(len(names(["tools/release/images.json"])), len(IMAGES))

    def test_a_record_for_any_image_or_the_compose_file(self):
        self.assertTrue(changed.needs_record(changed.pick(IMAGES, ["services/redis/start.sh"]), ["services/redis/start.sh"]))
        self.assertTrue(changed.needs_record([], ["deploy/release/compose.yaml"]))
        self.assertTrue(changed.needs_record([], None))
        self.assertFalse(changed.needs_record([], ["docs/adr/0011-ci-and-releases.md", "deploy/README.md", "deploy/cosign.pub"]))

    def test_a_record_for_the_deployers_own_files(self):
        # #233: the record carries them, so a change to one must publish one.
        listed = changed.deployer_files((ROOT / changed.DEPLOYER_LIST).read_text())
        for f in ["deploy/deployer/drill.sh", "deploy/deployer/drill.py", "deploy/deployer/namuroh-drill.timer",
                  "tools/release/verify.sh", "deploy/deployer/files.txt"]:
            with self.subTest(f=f):
                self.assertTrue(changed.needs_record([], [f], listed))
        # Installed by hand only, so no record: the key, launch.sh, the deployer's own unit; and tests.
        self.assertFalse(changed.needs_record([], ["deploy/cosign.pub", "deploy/deployer/launch.sh",
                                                   "deploy/deployer/namuroh-deployer.service",
                                                   "deploy/deployer/test.sh"], listed))

    def test_build_contexts_name_folders(self):
        # build-push-action takes one name=path a line (release.yaml).
        root = Path(changed.__file__).resolve().parents[2]
        for i in IMAGES:
            for line in i.get("build_contexts", "").splitlines():
                name, _, path = line.partition("=")
                self.assertRegex(name, r"^[a-z][a-z0-9-]*$", i["name"])
                self.assertTrue((root / path).is_dir(), (i["name"], line))

    def test_every_image_has_a_dockerfile(self):
        root = Path(changed.__file__).resolve().parents[2]
        for i in IMAGES:
            self.assertTrue((root / i["context"] / "Dockerfile").is_file(), i["name"])

    def test_a_target_is_a_stage_and_not_the_last(self):
        # build-push-action builds the last stage when target is empty, so a
        # named target must be another stage: the context's default image
        # is its last.
        root = Path(changed.__file__).resolve().parents[2]
        targets = [i for i in IMAGES if i.get("target")]
        self.assertEqual([i["name"] for i in targets], ["app-render"])
        for i in targets:
            stages = re.findall(r"(?im)^FROM\s+\S+\s+AS\s+(\S+)\s*$", (root / i["context"] / "Dockerfile").read_text())
            self.assertIn(i["target"], stages, i["name"])
            self.assertNotEqual(i["target"], stages[-1], i["name"])

    def test_no_release_holds_the_local_fixtures(self):
        # tools/fixtures/ publishes pages in the local stack and the tests;
        # production publishes none until a page is real (Stage 2). No image
        # builds from it, and the release's compose file never names it.
        root = Path(changed.__file__).resolve().parents[2]
        for i in IMAGES:
            folders = [i["context"]] + [l.partition("=")[2] for l in i.get("build_contexts", "").splitlines()]
            for f in folders:
                self.assertFalse(Path(f).as_posix().startswith("tools/fixtures"), (i["name"], f))
        self.assertNotIn("fixtures", (root / "deploy/release/compose.yaml").read_text())


if __name__ == "__main__":
    unittest.main()
