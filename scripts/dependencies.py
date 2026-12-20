"""Serial, content-addressed dependency mirrors for Linux x64."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

import snapshot as s

LOCK = json.loads((s.ROOT / "linux-x64-159.0.8154.112.json").read_text())
DEPS = LOCK["dependencies"]
MIN_SIZE = 100 * 1024**2


def verify(path, spec):
    if path.stat().st_size != spec["size"] or s.digest(path).hexdigest() != spec["sha256"]:
        raise ValueError(f"Invalid dependency: {path}")


def publish_gcs(spec, work):
    part = work / "part"
    s.run("curl", "-fsSL", "--connect-timeout", "20", "--max-time", "900",
          spec["url"], "-o", part)
    verify(part, spec)
    s.publish_image(part, "gcs-" + spec["sha256"])


def image_tag(name, spec):
    return "gcs-" + spec["sha256"] if "sha256" in spec else git_tag(name, spec)


def publish(name):
    spec = DEPS[name]
    if "size" in spec and spec["size"] < MIN_SIZE:
        print("Direct download", name, spec["size"], "bytes")
        return
    tag = image_tag(name, spec)
    if s.image_exists(tag):
        print("Reusing", tag)
        return
    print("Checking", name, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        if "sha256" in spec:
            publish_gcs(spec, Path(tmp))
        else:
            publish_git(name, spec, Path(tmp))


def git_tag(name, spec):
    return f"git-{name}-{spec['revision']}"


def publish_git(name, spec, work):
    repo = work / "source.git"
    rev = spec["revision"]
    s.run("git", "init", "-q", "--bare", "--object-format=sha1", repo)
    s.run("git", "-c", "protocol.version=2", "-c", "http.lowSpeedLimit=1024",
          "-c", "http.lowSpeedTime=45", "fetch", "--depth=1", "--no-tags",
          "--no-recurse-submodules", spec["url"], rev, cwd=repo)
    if subprocess.check_output(["git", "rev-parse", "FETCH_HEAD"], cwd=repo,
                               text=True).strip() != rev:
        raise ValueError("Unexpected Git revision")
    pack = work / "data.pack"
    with pack.open("wb") as out:
        s.run("git", "pack-objects", "--stdout", "--revs", "--threads=2",
              cwd=repo, input=(rev + "\n").encode(), stdout=out)
    size = pack.stat().st_size
    if size < MIN_SIZE:
        print("Direct download", name, size, "bytes")
        return
    parts = []
    with pack.open("rb") as src:
        while src.tell() < pack.stat().st_size:
            part = work / "part"
            with part.open("wb") as dst:
                s.copy_bytes(src, dst, min(s.CHUNK, pack.stat().st_size - src.tell()))
            sha = s.digest(part).hexdigest()
            parts.append(dict(size=part.stat().st_size, sha256=sha))
            s.publish_image(part, "pack-" + sha)
    manifest = work / "manifest.json"
    manifest.write_text(json.dumps(dict(revision=rev, parts=parts), sort_keys=True))
    print(name, pack.stat().st_size, "bytes", s.digest(manifest).hexdigest())
    s.publish_image(manifest, git_tag(name, spec))


def restore_git(name, spec, work):
    manifest = work / "manifest.json"
    s.extract(git_tag(name, spec), manifest.name, manifest)
    data = json.loads(manifest.read_text())
    rev = spec["revision"]
    if data["revision"] != rev or not data["parts"]:
        raise ValueError("Unexpected Git manifest")
    pack = work / "data.pack"
    with pack.open("wb") as dst:
        for item in data["parts"]:
            if not re.fullmatch("[a-f0-9]{64}", item["sha256"]) or not 0 < item["size"] <= s.CHUNK:
                raise ValueError("Unexpected Git part")
            part = work / "part"
            s.extract("pack-" + item["sha256"], "part", part)
            verify(part, item)
            with part.open("rb") as src:
                s.copy_bytes(src, dst, item["size"])
            part.unlink()
    repo = work / "repo"
    s.run("git", "init", "-q", repo)
    (repo / ".git/shallow").write_text(rev + "\n")
    with pack.open("rb") as src:
        s.run("git", "index-pack", "--stdin", cwd=repo, stdin=src)
    s.run("git", "remote", "add", "origin", spec["url"], cwd=repo)
    s.run("git", "checkout", "-q", "--detach", rev, cwd=repo)
    return repo


def restore(name, cache):
    spec = DEPS[name]
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / (spec["sha256"] if "sha256" in spec else git_tag(name, spec))
    if target.exists():
        if "sha256" in spec:
            verify(target, spec)
        elif subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=target,
                                     text=True).strip() != spec["revision"]:
            raise ValueError("Existing checkout has a different revision")
    else:
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            work = Path(tmp)
            if "sha256" in spec:
                result = work / "part"
                s.extract("gcs-" + spec["sha256"], "part", result)
                verify(result, spec)
            else:
                result = restore_git(name, spec, work)
            result.rename(target)
    print("Cached", name, target)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["publish", "restore"])
    parser.add_argument("names", nargs="+", metavar="NAME", help=", ".join(DEPS))
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    if not args.names or set(args.names) - DEPS.keys():
        parser.error("specify dependency names from --help")
    if args.command == "restore" and not args.cache:
        parser.error("restore requires --cache")
    for name in dict.fromkeys(args.names):
        if args.command == "publish":
            publish(name)
        else:
            restore(name, args.cache.resolve())


if __name__ == "__main__":
    main()
