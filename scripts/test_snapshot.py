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

    def test_crane_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            part = root / "part"
            part.write_bytes(b"hello-crane")
            pushed = {}

            real_run = subprocess.run
            real_popen = subprocess.Popen

            def fake_subproc_run(cmd, **opts):
                seq = list(cmd)
                if seq[:2] == ["crane", "digest"]:
                    ref = seq[2]
                    if ref in pushed:
                        return subprocess.CompletedProcess(seq, 0, "", "")
                    return subprocess.CompletedProcess(seq, 1, "", "MANIFEST_UNKNOWN")
                if seq[:2] == ["crane", "append"]:
                    layer = Path(seq[seq.index("-f") + 1])
                    ref = seq[seq.index("-t") + 1]
                    pushed[ref] = layer.read_bytes()
                    return subprocess.CompletedProcess(seq, 0, "", "")
                return real_run(cmd, **opts)

            class FakeExport:
                def __init__(self, data):
                    self.stdout = tempfile.TemporaryFile()
                    self.stdout.write(data)
                    self.stdout.seek(0)

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    self.stdout.close()

                def wait(self):
                    return 0

            def fake_popen(cmd, **kw):
                seq = list(cmd)
                if seq[:2] == ["crane", "export"]:
                    return FakeExport(pushed[seq[3]])
                return real_popen(cmd, **kw)

            with patch.object(s, "OCI_BACKEND", "crane"), patch.object(s, "CRANE", "crane"), \
                 patch.object(s.subprocess, "run", side_effect=fake_subproc_run), \
                 patch.object(s.subprocess, "Popen", side_effect=fake_popen):
                self.assertFalse(s.image_exists("test-tag"))
                s.publish_image(part, "test-tag")
                self.assertTrue(s.image_exists("test-tag"))
                out = root / "out"
                s.extract("test-tag", "part", out)
                self.assertEqual(out.read_bytes(), b"hello-crane")


if __name__ == "__main__":
    unittest.main()
