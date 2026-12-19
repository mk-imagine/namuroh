"""Tests record.py: python3 -m unittest discover -s tools/release -p 'test_*.py'"""

import unittest

from record import RecordError, build

R = "ghcr.io/mk-imagine"
X, Y = "a" * 40, "b" * 40
D = "d" * 64


def ref(name: str, d: str) -> str:
    return f"{R}/namuroh-{name}@sha256:{d * 64}"


class Build(unittest.TestCase):
    def test_first_record_needs_every_image(self):
        rec = build(["a", "b"], None, {"a": ref("a", "1"), "b": ref("b", "2")}, X, R, D)
        self.assertEqual(rec, {"commit": X, "deployer": {"version": D}, "images": {"a": ref("a", "1"), "b": ref("b", "2")}})
        with self.assertRaisesRegex(RecordError, "no digest for b"):
            build(["a", "b"], None, {"a": ref("a", "1")}, X, R, D)

    def test_unchanged_images_keep_the_previous_digest(self):
        prev = {"commit": X, "images": {"a": ref("a", "1"), "b": ref("b", "2")}}
        rec = build(["a", "b"], prev, {"a": ref("a", "3")}, Y, R, D)
        self.assertEqual(rec, {"commit": Y, "deployer": {"version": D}, "images": {"a": ref("a", "3"), "b": ref("b", "2")}})

    def test_nothing_released_keeps_everything(self):
        prev = {"commit": X, "images": {"a": ref("a", "1"), "b": ref("b", "2")}}
        self.assertEqual(build(["a", "b"], prev, {}, Y, R, D)["images"], prev["images"])

    def test_an_image_no_longer_listed_is_dropped(self):
        prev = {"commit": X, "images": {"a": ref("a", "1"), "old": ref("old", "2")}}
        self.assertEqual(build(["a"], prev, {}, Y, R, D)["images"], {"a": ref("a", "1")})

    def test_refusals(self):
        for names, prev, released, commit, why in [
            (["a"], None, {"z": ref("z", "1"), "a": ref("a", "1")}, X, "doesn't list: z"),
            (["a"], None, {"a": f"{R}/namuroh-a:main"}, X, "isn't"),
            (["a"], None, {"a": ref("b", "1")}, X, "isn't"),
            (["a"], None, {"a": "evil.example/namuroh-a@sha256:" + "1" * 64}, X, "isn't"),
            (["a"], {"images": {"a": "evil.example/namuroh-a@sha256:" + "1" * 64}}, {}, X, "isn't"),
            (["a"], None, {"a": ref("a", "1")}, "abc", "not a full commit"),
        ]:
            with self.subTest(why=why), self.assertRaisesRegex(RecordError, why):
                build(names, prev, released, commit, R, D)

    def test_the_deployer_files_version(self):
        # #233: the record names the version of the deployer's files it carries.
        for bad in ["", "d" * 63, "D" * 64, "../" + "d" * 61, None]:
            with self.subTest(bad=bad), self.assertRaisesRegex(RecordError, "deployer's files"):
                build(["a"], None, {"a": ref("a", "1")}, X, R, bad or "")


if __name__ == "__main__":
    unittest.main()
