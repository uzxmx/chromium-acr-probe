"""Linux x64 dependency overlay for a pinned local Chromium checkout."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import dependencies as d
import snapshot as s

REV = d.LOCK["chromium"]
TOOLS = "c4cdaeebba9b9ed92d041997317ffdbd042158ac"
TAG = f"full-{REV[:12]}-linux-x64"
REUSE = ("v8", "dawn", "devtools-frontend", "catapult")
ARGS = 'target_cpu="x64" is_debug=false is_component_build=true symbol_level=0 use_remoteexec=false'


def git(path, *args):
    return subprocess.check_output(["git", *args], cwd=path, text=True).strip()


def check_head(repo, rev):
    if git(repo, "rev-parse", "HEAD") != rev:
        raise ValueError(f"Wrong revision in {repo}")


def check(root):
    src = root / "checkout/src"
    check_head(src, REV)
    check_head(root / "depot_tools", TOOLS)
    for name in REUSE:
        spec = d.DEPS[name]
        check_head(src / spec["path"], spec["revision"])
    for rel in ("checkout/.gclient", "checkout/.gclient_entries", "sync.json",
                "checkout/src/build/config/gclient_args.gni"):
        if not (root / rel).is_file():
            raise ValueError(f"Missing {rel}")
    env = dict(os.environ, DEPOT_TOOLS_UPDATE="0", PYTHONDONTWRITEBYTECODE="1",
               PATH=f"{root}/depot_tools/python-bin:{root}/depot_tools:" + os.environ["PATH"])
    s.run(root / "depot_tools/gn", "gen", "out/Workbench", "--args=" + ARGS,
          "--fail-on-unused-args", cwd=src, env=env)
    if not (src / "out/Workbench/build.ninja").is_file():
        raise ValueError("GN did not generate build.ninja")


def tracked(repo):
    # Exclude files only. Gitlinks are independent worktrees, including recursive DEPS.
    data = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=repo)
    return {os.fsdecode(row.split(b"\t", 1)[1]) for row in data.split(b"\0")
            if row and not row.startswith(b"160000 ")}


def file_list(root, external, output):
    ignored = {"checkout/src/.git", "checkout/src/out"}
    skip = set()
    for rel in ["checkout/src"] + ["checkout/src/" + d.DEPS[key]["path"] for key in external]:
        repo = root / rel
        # Do not omit hook-generated changes to tracked files.
        changed = subprocess.check_output(["git", "diff", "HEAD", "--ignore-submodules=all",
                                           "--name-only", "-z"], cwd=repo)
        modified = set(map(os.fsdecode, changed.split(b"\0")))
        skip.update(rel + "/" + f for f in tracked(repo) - modified)
        ignored.add(rel + "/.git")
    with output.open("wb") as out:
        for base, dirs, files in os.walk(root):
            prefix = Path(base).relative_to(root)
            dirs.sort()
            for item in dirs[:] + sorted(files):
                rel = (prefix / item).as_posix()
                if rel in ignored or item == "__pycache__":
                    if item in dirs:
                        dirs.remove(item)
                    continue
                if rel in skip or item.endswith(".pyc"):
                    continue
                if item in (".git-credentials", ".netrc", ".boto", ".gitcookies"):
                    raise ValueError(f"Unexpected credential file {rel}")
                if rel.endswith("/.git/config"):
                    config = (root / rel).read_text()
                    if re.search(r"(?i)extraheader|https?://[^/\s]+@|credential\s*=", config):
                        raise ValueError(f"Nonportable Git configuration {rel}")
                out.write(os.fsencode(rel) + b"\0")


def part_tag(sha):
    return "overlay-" + sha


def upload(stream, work):
    parts = []
    part = work / "part"
    while True:
        with part.open("wb") as dst:
            while dst.tell() < s.CHUNK:
                block = stream.read(min(1024**2, s.CHUNK - dst.tell()))
                if not block:
                    break
                dst.write(block)
        size = part.stat().st_size
        if not size:
            break
        sha = s.digest(part).hexdigest()
        s.publish_image(part, part_tag(sha))
        parts.append(dict(size=size, sha256=sha))
    if not parts:
        raise ValueError("Empty archive")
    return parts


def publish(root):
    check_head(root / "checkout/src", REV)
    external = [name for name in REUSE if s.image_exists(d.git_tag(name, d.DEPS[name]))]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        files = work / "files"
        file_list(root, external, files)
        # Stream directly into bounded parts. Never materialize a second full archive.
        with subprocess.Popen(["tar", "--format=gnu", "--no-recursion", "--hard-dereference",
                               "--owner=0", "--group=0", "--mtime=@0", "--null",
                               "-T", str(files), "-cf", "-"], cwd=root, stdout=subprocess.PIPE) as tar:
            with subprocess.Popen(["gzip", "-1n"], stdin=tar.stdout, stdout=subprocess.PIPE) as gz:
                tar.stdout.close()
                try:
                    parts = upload(gz.stdout, work)
                finally:
                    gz.stdout.close()
                if gz.wait() or tar.wait():
                    raise RuntimeError("Archive creation failed")
        manifest = work / "manifest.json"
        manifest.write_text(json.dumps(dict(format=1, chromium=REV, tools=TOOLS,
                                             external=external, parts=parts), sort_keys=True))
        sha = s.digest(manifest).hexdigest()
        print("Manifest SHA256", sha, "parts", len(parts), "bytes", sum(p["size"] for p in parts))
        s.publish_image(manifest, TAG + "-" + sha)


def download(cache, sha):
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("Invalid SHA-256")
    cache.mkdir(parents=True, exist_ok=True)
    manifest = cache / sha
    if not manifest.exists() or s.digest(manifest).hexdigest() != sha:
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            path = Path(tmp) / "manifest.json"
            s.extract(TAG + "-" + sha, path.name, path)
            if s.digest(path).hexdigest() != sha:
                raise ValueError("Manifest digest mismatch")
            path.replace(manifest)
    data = json.loads(manifest.read_text())
    if (data["format"] != 1 or data["chromium"] != REV or data["tools"] != TOOLS
            or not data["parts"] or not set(data["external"]).issubset(REUSE)):
        raise ValueError("Wrong snapshot")
    for spec in data["parts"]:
        key = spec["sha256"]
        if not re.fullmatch("[0-9a-f]{64}", key) or not 0 < spec["size"] <= s.CHUNK:
            raise ValueError("Invalid part")
        dest = cache / key
        if dest.is_file() and dest.stat().st_size == spec["size"] and s.digest(dest).hexdigest() == key:
            continue
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            path = Path(tmp) / "part"
            s.extract(part_tag(key), "part", path)
            d.verify(path, spec)
            path.replace(dest)
    return data


def restore(source, target, sha):
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    if git(source, "rev-parse", "--verify", REV + "^{commit}") != REV:
        raise ValueError("Missing Stable commit")
    cache = target.parent / "full-cache"
    data = download(cache, sha)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        root = Path(tmp) / "work"
        src = root / "checkout/src"
        src.parent.mkdir(parents=True)
        s.run("git", "clone", "--local", "--no-checkout", "--", source, src)
        s.run("git", "remote", "set-url", "origin", s.UPSTREAM, cwd=src)
        s.run("git", "checkout", "-q", "--detach", REV, cwd=src)
        for name in data["external"]:
            spec = d.DEPS[name]
            dest = src / spec["path"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=cache) as temp:
                repo = d.restore_git(name, spec, Path(temp))
                repo.rename(dest)
        with subprocess.Popen(["tar", "--no-same-owner", "-xzf", "-"], cwd=root,
                              stdin=subprocess.PIPE) as tar:
            with tar.stdin:
                for part in data["parts"]:
                    with (cache / part["sha256"]).open("rb") as f:
                        shutil.copyfileobj(f, tar.stdin)
            if tar.wait():
                raise RuntimeError("Extraction failed")
        root.rename(target)
    check(target)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["check", "publish", "restore"])
    parser.add_argument("root", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    root = args.root.absolute()
    if args.action == "restore":
        if not args.source or not args.sha256:
            parser.error("restore requires --source and --sha256")
        restore(args.source.resolve(), root, args.sha256)
    elif args.action == "check":
        check(root)
    else:
        publish(root)


if __name__ == "__main__":
    main()
