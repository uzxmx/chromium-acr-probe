import base64
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import snapshot as s


class SnapshotTest(unittest.TestCase):
    def test_plan(self):
        files = s.inventory()
        plan = {k: n for g, paths in s.groups(files).items() for k, n in s.parts(g, paths, files)}
        self.assertEqual(len(plan), 30)
        self.assertEqual(sum(plan.values()), 15624709477)
        self.assertEqual(s.tag("pack07-000", s.PROBE), s.PROBE_TAG)

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            cache = root / "cache"
            s.run("git", "init", "-b", "main", src)
            for i in range(2):
                (src / "file").write_bytes(os.urandom(1200))
                s.run("git", "add", "file", cwd=src)
                s.run("git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                      "commit", "-m", str(i), cwd=src)
            s.run("git", "gc", cwd=src)
            repo = src / ".git"
            files = {}
            for p in [repo / "HEAD", repo / "packed-refs", *(repo / "objects/pack").glob("pack-*")]:
                files[str(p.relative_to(repo))] = dict(size=p.stat().st_size,
                    md5Hash=base64.b64encode(s.digest(p, "md5").digest()).decode())

            def fetch(path, spec, dest):
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(repo / path, dest)
                s.check(dest, spec)

            def publish(part, name, resume=True):
                shutil.copyfile(part, root / name)

            def pull(name, member, target):
                shutil.copyfile(root / name, target)

            with patch.object(s, "CHUNK", 1024), patch.object(s, "fetch", fetch), \
                 patch.object(s, "publish_image", publish), patch.object(s, "extract", pull):
                s.publish(files)
                first = next(root.glob("*-pack01-000-*"))
                good = first.read_bytes()
                first.write_bytes(b"x" * len(good))
                with self.assertRaisesRegex(ValueError, "Invalid part"):
                    s.restore(files, cache, 1)
                self.assertFalse((cache / "chromium-src.git").exists())
                first.write_bytes(good)
                # A completed part must be reused even if its remote copy is lost.
                next(root.glob("*-pack01-001-*")).unlink()
                with patch.object(s, "run", wraps=s.run) as run:
                    s.restore(files, cache, 2)
                    self.assertFalse(any(c.args[1] in ("fsck", "rev-list") for c in run.call_args_list))
                (cache / "chromium-src.git").rename(root / "quick.git")
                with patch.object(s, "run", wraps=s.run) as run:
                    s.restore(files, cache, 2, fsck=True)
                    self.assertEqual(sum(c.args[:4] == ("git", "fsck", "--full", "--no-dangling")
                                         for c in run.call_args_list), 1)

                def head(path):
                    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=path)
                self.assertEqual(head(src), head(cache / "chromium-src.git"))
                with self.assertRaises(FileExistsError):
                    s.restore(files, cache, 1)


if __name__ == "__main__":
    unittest.main()
