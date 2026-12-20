import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import full as f


class FullTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.storage = self.root / "registry"
        self.storage.mkdir()
        self.work = self.root / "runner"
        self.src = self.work / "checkout/src"
        self.src.mkdir(parents=True)
        f.s.run("git", "init", "-q", self.src)
        (self.src / "DEPS").write_text("tracked")
        f.s.run("git", "add", "DEPS", cwd=self.src)
        f.s.run("git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                "commit", "-qm", "base", cwd=self.src)
        self.rev = f.git(self.src, "rev-parse", "HEAD")
        (self.src / "out").mkdir()
        (self.src / "out/skip").touch()
        binary = self.src / "tool"
        binary.write_text("program")
        binary.chmod(0o755)
        (self.src / "link").symlink_to("tool")
        (self.work / "checkout/.gclient").touch()

    def push(self, path, name):
        shutil.copyfile(path, self.storage / name)

    def pull(self, name, member, path):
        shutil.copyfile(self.storage / name, path)

    def test_files(self):
        output = self.root / "list"
        f.file_list(self.work, [], output)
        names = output.read_bytes().split(b"\0")
        self.assertIn(b"checkout/src/link", names)
        self.assertIn(b"checkout/.gclient", names)
        self.assertNotIn(b"checkout/src/DEPS", names)
        self.assertNotIn(b"checkout/src/out/skip", names)
        self.assertNotIn(b"checkout/src/.git/config", names)

    def test_parts(self):
        cache = self.root / "cache"
        with patch.object(f.s, "CHUNK", 3), patch.object(f.s, "publish_image", self.push), \
             patch.object(f.s, "extract", side_effect=self.pull) as pull:
            parts = f.upload(io.BytesIO(b"abcdefg"), self.root)
            self.assertEqual([p["size"] for p in parts], [3, 3, 1])
            manifest = self.root / "manifest.json"
            manifest.write_text(json.dumps(dict(format=1, chromium=f.REV, tools=f.TOOLS,
                                                external=[], parts=parts)))
            sha = f.s.digest(manifest).hexdigest()
            self.push(manifest, f.TAG + "-" + sha)
            part = self.storage / f.part_tag(parts[-1]["sha256"])
            part.write_bytes(b"x")
            with self.assertRaises(ValueError):
                f.download(cache, sha)
            part.write_bytes(b"g")
            pull.reset_mock()
            f.download(cache, sha)
            pull.assert_called_once()
            self.assertEqual((cache / parts[0]["sha256"]).read_bytes(), b"abc")

    @unittest.skipUnless(sys.platform.startswith("linux"), "GNU tar on Linux")
    def test_roundtrip(self):
        with patch.object(f, "REV", self.rev), patch.object(f.s, "image_exists", return_value=False), \
             patch.object(f.s, "publish_image", self.push), patch.object(f.s, "extract", self.pull), \
             patch.object(f, "check") as check:
            f.publish(self.work)
            sha = next(self.storage.glob("full-*")).name[-64:]
            dest = self.root / "clone"
            f.restore(self.src, dest, sha)
            check.assert_called_once_with(dest)
            src = dest / "checkout/src"
            self.assertTrue((src / "link").is_symlink())
            self.assertTrue((src / "tool").stat().st_mode & 0o111)
            self.assertEqual((src / "DEPS").read_text(), "tracked")
            self.assertEqual(f.git(src, "rev-parse", "HEAD"), self.rev)
            with self.assertRaises(FileExistsError):
                f.restore(self.src, dest, sha)


if __name__ == "__main__":
    unittest.main()
