"""changed.py's choice of images, offline; and each image's paths against
what its build reads (#234), which needs git for the tracked files."""

import copy
import json
import posixpath
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import changed

IMAGES = json.loads(Path(changed.__file__).with_name("images.json").read_text())
ROOT = Path(changed.__file__).resolve().parents[2]


def names(files, before=None):
    return [i["name"] for i in changed.pick(IMAGES, files, before)]


def edited(name, **keys):
    """IMAGES as an earlier images.json, with one entry's keys set (None: removed)."""
    out = copy.deepcopy(IMAGES)
    entry = next(i for i in out if i["name"] == name)
    for k, v in keys.items():
        if v is None:
            entry.pop(k, None)
        else:
            entry[k] = v
    return out


class Pick(unittest.TestCase):
    def test_one_service(self):
        self.assertEqual(names(["services/gateway/src/web.rs"]), ["gateway"])

    def test_a_contract_rebuilds_its_service_and_the_app(self):
        # The app generates its types from each contract it calls (ADR 0018).
        self.assertEqual(names(["contracts/whoami/contract.json"]), ["whoami", "app", "app-render"])
        self.assertEqual(names(["contracts/pages/contract.json"]), ["pages", "app", "app-render"])
        self.assertEqual(names(["contracts/quakes/contract.json"]), ["quakes", "app", "app-render"])
        self.assertEqual(names(["contracts/lottery/contract.json"]), ["lottery", "app", "app-render"])
        # Builds read only contract.json (#234); the OpenAPI files are for
        # the contracts check and the conformance suite, in no image.
        self.assertEqual(names(["contracts/pages/openapi.yaml", "contracts/whoami/openapi.yaml",
                                "contracts/quakes/openapi.yaml", "contracts/lottery/openapi.yaml",
                                "contracts/README.md"]), [])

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
        # Its contract rebuilds the app too (above).
        for f in ["services/quakes/src/fetch.rs", "services/quakes/Cargo.lock", "services/quakes/gen/src/main.rs",
                  "services/quakes/feed.schema.json"]:
            self.assertEqual(names([f]), ["quakes"], f)
        for f in ["services/quakes/tests/db.rs", "services/quakes/testdata/2.5_day.sample.json",
                  "services/quakes/README.md", "services/quakes/test-db.sh"]:
            self.assertEqual(names([f]), [], f)

    def test_only_what_goes_into_the_lotterys_image(self):
        # As quake watch's (#234): the service, its helper package, and the
        # locks its build installs from. What the locks are made from, the
        # test tools, the tests and the README are in no image.
        for f in ["services/lottery/Dockerfile", "services/lottery/lottery/value.py", "services/lottery/namuroh/web.py",
                  "services/lottery/requirements.txt", "services/lottery/gen/requirements.txt",
                  "services/lottery/feed.schema.json"]:
            self.assertEqual(names([f]), ["lottery"], f)
        for f in ["services/lottery/requirements.in", "services/lottery/gen/requirements.in",
                  "services/lottery/requirements-dev.txt", "services/lottery/tests/test_value.py",
                  "services/lottery/test-db/test_db.py", "services/lottery/test-db.sh", "services/lottery/README.md"]:
            self.assertEqual(names([f]), [], f)

    def test_only_what_goes_into_keycloaks_image(self):
        # #234: Keycloak's image is built from its Dockerfile, owner-run.sh
        # and file-env.sh alone. Its realm files, tests, checks and README
        # change nothing in it, so they mustn't restart it in production:
        # each restart is 17-27 s with no sign-in.
        for f in ["services/keycloak/Dockerfile", "services/keycloak/owner-run.sh"]:
            self.assertEqual(names([f]), ["keycloak"], f)
        # keycloak-config copies file-env.sh too, from the named context.
        self.assertEqual(names(["services/keycloak/file-env.sh"]), ["keycloak", "keycloak-config"])
        for f in ["services/keycloak/realm/local/namuroh.json", "services/keycloak/realm/local/master.json",
                  "services/keycloak/README.md", "services/keycloak/test.sh", "services/keycloak/upgrade-test.sh",
                  "services/keycloak/check.py", "services/keycloak/lockout_check.py", "services/keycloak/realm_check.py",
                  "services/keycloak/realm_drift.py"]:
            self.assertEqual(names([f]), [], f)
        # Production's realm is in keycloak-config's image, not Keycloak's.
        self.assertEqual(names(["services/keycloak/realm/production/namuroh.json"]), ["keycloak-config"])

    def test_docs_and_ci_release_nothing(self):
        self.assertEqual(names(["docs/adr/0011-ci-and-releases.md", ".github/workflows/ci.yaml", "infra/network.tf"]), [])

    def test_no_prefix_confusion(self):
        self.assertEqual(names(["services/keycloak-config/Dockerfile"]), ["keycloak-config"])

    def test_everything_without_a_usable_before(self):
        self.assertEqual(len(changed.pick(IMAGES, None)), len(IMAGES))
        self.assertIsNone(changed.changed_files("0" * 40, "a" * 40))
        self.assertIsNone(changed.changed_files("not-a-sha", "a" * 40))

    def test_everything_when_the_list_changes_with_no_earlier_list(self):
        self.assertEqual(len(names([changed.LIST])), len(IMAGES))
        self.assertIsNone(changed.images_at("0" * 40))

    def test_a_new_entry_releases_that_image_alone(self):
        # #234: adding app-render (#236), then quake watch (#244), released
        # every image, and Keycloak restarted each time with nothing changed.
        for new in ("quakes", "lottery", "egress"):
            self.assertEqual(names([changed.LIST], [i for i in IMAGES if i["name"] != new]), [new])

    def test_an_entry_built_differently_releases_its_context(self):
        self.assertEqual(names([changed.LIST], edited("keycloak-config", build_contexts="keycloak=services")),
                         ["keycloak-config"])
        self.assertEqual(names([changed.LIST], edited("redis", context="services/redis-old")), ["redis"])
        # A key added or dropped counts too: app-render with no target was the app.
        self.assertEqual(names([changed.LIST], edited("app-render", target=None)), ["app", "app-render"])

    def test_narrower_paths_alone_release_nothing(self):
        # The old paths covered every file the build reads, so the image
        # already holds them: the narrowing #234 made releases no image.
        before = edited("keycloak", paths=["services/keycloak/"])
        before = [{**i, "paths": ["services/app/", "contracts/"]} if i["context"] == "services/app" else i for i in before]
        self.assertEqual(names([changed.LIST], before), [])
        self.assertTrue(changed.needs_record([], [changed.LIST]))

    def test_wider_paths_release_the_image(self):
        # A file a path now reaches may have changed before without a release.
        self.assertEqual(names([changed.LIST], edited("keycloak", paths=["services/keycloak/Dockerfile"])), ["keycloak"])
        self.assertEqual(names([changed.LIST], edited("redis", paths=["services/redis/start.sh"])), ["redis"])

    def test_the_list_unchanged_but_reordered_releases_nothing(self):
        self.assertEqual(names([changed.LIST], list(reversed(IMAGES))), [])
        # A file change still releases its image beside the list's.
        self.assertEqual(names([changed.LIST, "services/proxy/Caddyfile"], IMAGES), ["proxy"])

    def test_an_entry_removed_publishes_a_record_without_it(self):
        before = IMAGES + [{"name": "gone", "context": "services/gone", "paths": ["services/gone/"]}]
        self.assertEqual(names([changed.LIST], before), [])
        self.assertTrue(changed.needs_record([], [changed.LIST]))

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


# --- What each build reads (#234) ---------------------------------------------
# Enough of a Dockerfile reader for these images to list the files a build of
# the released target reads: its Dockerfile, its context's .dockerignore, and
# what each stage the target depends on copies from the context or from a
# named build context, less what .dockerignore leaves out. It refuses what it
# doesn't model (heredocs, bind mounts, variables or JSON in sources, other
# flags, character classes), so it can't undercount without saying so.
COPY_FLAGS = {"from", "chown", "chmod", "link", "checksum"}


def tracked(root=ROOT):
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True, check=True)
    return [f for f in out.stdout.split("\0") if f and (root / f).is_file()]


def glob(pattern):
    """A path pattern, `*` and `?` within one name, as Go's filepath.Match reads it."""
    if re.search(r"[\[\]\\]|\*\*", pattern):
        raise ValueError(f"pattern not handled: {pattern}")
    return re.compile("".join("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c) for c in pattern))


def within(rel, rx):
    """The pattern matches the path or a folder holding it."""
    parts = rel.split("/")
    return any(rx.fullmatch("/".join(parts[:n])) for n in range(1, len(parts) + 1))


def ignores(root, folder):
    """A folder's .dockerignore, as (exception, pattern) pairs, in order."""
    path = root / folder / ".dockerignore"
    lines = [l.strip() for l in path.read_text().splitlines()] if path.is_file() else []
    return [(l.startswith("!"), glob(posixpath.normpath(l.lstrip("!").strip()).lstrip("/")))
            for l in lines if l and not l.startswith("#")]


def ignored(rel, patterns):
    out = False
    for exception, rx in patterns:
        if within(rel, rx):
            out = not exception
    return out


def instructions(text):
    """(KEYWORD, arguments) per instruction: continuations joined, comment lines dropped."""
    out, cur = [], []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.endswith("\\"):
            cur.append(s[:-1])
            continue
        kw, _, rest = " ".join(cur + [s]).partition(" ")
        out.append((kw.upper(), rest.strip()))
        cur = []
    return out


def stages(text):
    out = []
    for kw, args in instructions(text):
        if re.search(r"<<-?[\"']?\w", args):
            raise ValueError(f"heredocs not handled: {kw} {args[:40]}")
        if kw == "FROM":
            m = re.fullmatch(r"(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", args, re.I)
            out.append({"name": (m[2] or "").lower(), "base": m[1].lower(), "copies": []})
        elif kw in ("COPY", "ADD"):
            words, flags = args.split(), {}
            while words[0].startswith("--"):
                key, _, value = words.pop(0)[2:].partition("=")
                if key not in COPY_FLAGS:
                    raise ValueError(f"{kw} --{key} not handled")
                flags[key] = value.lower()
            sources = [s for s in words[:-1] if not (kw == "ADD" and re.match(r"[a-z]+://", s))]
            if words[0].startswith("[") or any("$" in s for s in sources):
                raise ValueError(f"{kw} sources not handled: {args}")
            out[-1]["copies"].append((flags.get("from"), sources))
        elif kw == "RUN":
            for mount in re.findall(r"--mount=(\S+)", args):
                opts = dict(o.partition("=")[::2] for o in mount.split(","))
                if opts.get("type") != "cache" or "from" in opts:
                    raise ValueError(f"RUN --mount={mount} not handled")
    return out


def copied(root, folder, sources, files, patterns):
    inside = [f[len(folder) + 1:] for f in files if f.startswith(folder + "/")]
    out = set()
    for src in sources:
        src = posixpath.normpath(src).lstrip("/") or "."
        rx = glob(src)
        hits = {f"{folder}/{r}" for r in inside if not ignored(r, patterns) and (src == "." or within(r, rx))}
        if not hits:
            raise ValueError(f"{folder}: COPY {src} copies no tracked file")
        out |= hits
    return out


def reads(image, files, root=ROOT):
    """The tracked files a build of the image reads."""
    ctx = image["context"]
    named = dict(l.partition("=")[::2] for l in image.get("build_contexts", "").splitlines())
    all_stages = stages((root / ctx / "Dockerfile").read_text())
    by_name = {s["name"]: n for n, s in enumerate(all_stages) if s["name"]}
    if set(by_name) & set(named) or any(s["base"] in named for s in all_stages):
        raise ValueError("a build context named like a stage or a base image isn't handled")

    def stage(ref):
        return by_name.get(ref, int(ref) if ref and ref.isdigit() else None)

    todo, seen = [by_name[image["target"]] if image.get("target") else len(all_stages) - 1], set()
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        todo += [m for m in [stage(all_stages[n]["base"])] + [stage(f) for f, _ in all_stages[n]["copies"]] if m is not None]
    # A named context's own .dockerignore, if one appears, counts as read but
    # isn't applied: more files, never fewer.
    out = {f"{ctx}/Dockerfile"} | {f"{d}/.dockerignore" for d in [ctx, *named.values()] if (root / d / ".dockerignore").is_file()}
    for n in seen:
        for frm, sources in all_stages[n]["copies"]:
            if frm is None:
                out |= copied(root, ctx, sources, files, ignores(root, ctx))
            elif frm in named:
                out |= copied(root, named[frm], sources, files, [])
    return out


class Paths(unittest.TestCase):
    """Each image's paths are exactly the files its build reads (#234): a file
    it reads and no path covers would change production's image without a
    release; one a path covers and it doesn't read would release, and restart,
    an unchanged image. CI runs this on every PR (image-paths), since a new
    file, or a Dockerfile's edit, can change what a build reads."""

    def test_paths_are_what_each_build_reads(self):
        files = tracked()
        for i in IMAGES:
            with self.subTest(image=i["name"]):
                covered = {f for f in files if any(f.startswith(p) for p in i["paths"])}
                read = reads(i, files)
                self.assertEqual(sorted(read - covered), [], "its build reads these, and no path covers them")
                self.assertEqual(sorted(covered - read), [], "a path covers these, and its build doesn't read them")

    def test_each_path_is_a_file_or_a_folder(self):
        # A folder ends in "/", so services/keycloak can't also cover
        # services/keycloak-config.
        for i in IMAGES:
            for p in i["paths"]:
                with self.subTest(image=i["name"], path=p):
                    self.assertTrue((ROOT / p).is_dir() if p.endswith("/") else (ROOT / p).is_file())

    def test_the_reader(self):
        # On a made-up context: the target's stages only, a named context's
        # files, a glob, and not what .dockerignore leaves out.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            files = ["c/Dockerfile", "c/.dockerignore", "c/a.txt", "c/tests/t.txt", "c/main.go", "c/skip.go",
                     "c/README.md", "n/data.json", "n/other.json"]
            for f in files:
                (root / f).parent.mkdir(parents=True, exist_ok=True)
                (root / f).write_text("")
            (root / "c/.dockerignore").write_text("# not this one\nskip.go\n")
            (root / "c/Dockerfile").write_text(
                "FROM x AS base\nCOPY ./a.txt \\\n  ./\nFROM base AS test\nCOPY tests/ tests/\n"
                "FROM base AS unused\nCOPY README.md ./\n"
                "FROM y\nCOPY --from=base /a.txt /\nCOPY --from=ctx data.json /\nCOPY --chmod=644 *.go ./\n")
            image = {"name": "t", "context": "c", "build_contexts": "ctx=n"}
            self.assertEqual(reads(image, files, root), {"c/Dockerfile", "c/.dockerignore", "c/a.txt", "c/main.go", "n/data.json"})
            self.assertEqual(reads({**image, "target": "test"}, files, root),
                             {"c/Dockerfile", "c/.dockerignore", "c/a.txt", "c/tests/t.txt"})
            for bad in ["COPY --parents a.txt ./", "RUN --mount=type=bind,source=a.txt true", "COPY $X ./",
                        "COPY <<EOF /x", "COPY [\"a.txt\", \"./\"]", "COPY missing.txt ./", "COPY [ab].txt ./"]:
                with self.subTest(bad=bad):
                    (root / "c/Dockerfile").write_text(f"FROM x\n{bad}\n")
                    with self.assertRaises(ValueError):
                        reads(image, files, root)


if __name__ == "__main__":
    unittest.main()
