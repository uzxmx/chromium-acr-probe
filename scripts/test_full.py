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

    def test_platform_manifest_isolation(self):
        cache = self.root / "mac-cache"
        with patch.object(f.s, "CHUNK", 3), patch.object(f.s, "publish_image", self.push), \
             patch.object(f.s, "extract", side_effect=self.pull):
            parts = f.upload(io.BytesIO(b"xyz"), self.root)
            manifest = self.root / "manifest.json"
            manifest.write_text(json.dumps(dict(format=1, platform="mac-arm64",
                                                chromium=f.REV, tools=f.TOOLS,
                                                external=[], parts=parts)))
            sha = f.s.digest(manifest).hexdigest()
            mac_tag = f.PLATFORMS["mac-arm64"]["tag"] + "-" + sha
            self.push(manifest, mac_tag)
            data = f.download(cache, sha, platform="mac-arm64")
            self.assertEqual(data["platform"], "mac-arm64")
            # Reject a mac-arm64 manifest when requested as linux-x64.
            self.push(manifest, f.PLATFORMS["linux-x64"]["tag"] + "-" + sha)
            with self.assertRaises(ValueError):
                f.download(self.root / "linux-cache", sha, platform="linux-x64")

    @unittest.skipUnless(sys.platform.startswith("linux") or shutil.which("gtar"),
                         "GNU tar required")
    def test_roundtrip(self):
        with patch.object(f, "REV", self.rev), patch.object(f.s, "image_exists", return_value=False), \
             patch.object(f.s, "publish_image", self.push), patch.object(f.s, "extract", self.pull), \
             patch.object(f, "check") as check:
            f.publish(self.work, platform="mac-arm64")
            sha = next(self.storage.glob("full-*-mac-arm64-*")).name[-64:]
            dest = self.root / "clone"
            f.restore(self.src, dest, sha, platform="mac-arm64", skip_gn=True)
            check.assert_called_once_with(dest, platform="mac-arm64", skip_gn=True)
            src = dest / "checkout/src"
            self.assertTrue((src / "link").is_symlink())
            self.assertTrue((src / "tool").stat().st_mode & 0o111)
            self.assertEqual((src / "DEPS").read_text(), "tracked")
            self.assertEqual(f.git(src, "rev-parse", "HEAD"), self.rev)
            with self.assertRaises(FileExistsError):
                f.restore(self.src, dest, sha, platform="mac-arm64")


if __name__ == "__main__":
    unittest.main()
