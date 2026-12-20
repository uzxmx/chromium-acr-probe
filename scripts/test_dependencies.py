import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dependencies as d


class DependencyTest(unittest.TestCase):
    def test_skip_small_file_before_network(self):
        with patch.object(d.s, "image_exists") as lookup:
            d.publish("objdump")
            lookup.assert_not_called()

    def test_reuse_large_file(self):
        with patch.object(d.s, "image_exists", return_value=True), patch.object(d, "publish_gcs") as push:
            d.publish("rust")
            push.assert_not_called()

    def test_gcs_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            spec = dict(sha256="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
                        size=3)
            def pull(tag, member, path):
                path.write_bytes(b"abc")

            with patch.dict(d.DEPS, sample=spec), patch.object(d.s, "extract", side_effect=pull) as fetch:
                d.restore("sample", cache)
                d.restore("sample", cache)
                fetch.assert_called_once()
                (cache / spec["sha256"]).write_bytes(b"xxx")
                with self.assertRaises(ValueError):
                    d.restore("sample", cache)

    def test_shallow_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "source"
            cache = root / "cache"
            d.s.run("git", "init", "-q", src)
            for i in range(2):
                (src / "file").write_text(str(i))
                d.s.run("git", "add", "file", cwd=src)
                d.s.run("git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                        "commit", "-qm", str(i), cwd=src)

            def git(repo, *args):
                return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

            spec = dict(revision=git(src, "rev-parse", "HEAD"), url=src.as_uri())

            def push(part, tag):
                shutil.copyfile(part, root / tag)

            def pull(tag, member, path):
                shutil.copyfile(root / tag, path)

            with patch.dict(d.DEPS, sample=spec), patch.object(d.s, "CHUNK", 100), \
                 patch.object(d.s, "image_exists", return_value=False), \
                 patch.object(d.s, "publish_image", push), patch.object(d.s, "extract", pull):
                d.publish("sample")
                self.assertFalse(list(root.glob("pack-*")))
                self.assertFalse((root / d.git_tag("sample", spec)).exists())
                with patch.object(d, "MIN_SIZE", 1):
                    d.publish("sample")
                self.assertGreater(len(list(root.glob("pack-*"))), 1)
                part = next(root.glob("pack-*"))
                good = part.read_bytes()
                part.write_bytes(b"x" * len(good))
                with self.assertRaises(ValueError):
                    d.restore("sample", cache)
                self.assertFalse(list(cache.iterdir()))
                part.write_bytes(good)
                d.restore("sample", cache)
                repo = cache / d.git_tag("sample", spec)
                self.assertEqual(git(repo, "rev-parse", "HEAD"), spec["revision"])
                self.assertEqual(git(repo, "rev-list", "--count", "HEAD"), "1")
                self.assertEqual((repo / "file").read_text(), "1")
                d.restore("sample", cache)


if __name__ == "__main__":
    unittest.main()
