"""Publish and restore the pinned Chromium src Git bootstrap mirror."""
import argparse
import base64
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1712628"
IMAGE = "registry.cn-shanghai.aliyuncs.com/uzxmx/chromium-workbench"
SOURCE = f"https://storage.googleapis.com/chromium-git-cache/v2/chromium.googlesource.com-chromium-src/{VERSION}/"
UPSTREAM = "https://chromium.googlesource.com/chromium/src.git"
CHUNK = 512 * 1024**2
PROBE = "33f6d0135594075acd6830142aae2eec2f147fee4e60531cc7916f519ffb9795"
PROBE_TAG = "probe-50006676496"
DOCKER = os.getenv("DOCKER_BIN", "docker")
CRANE = os.getenv("CRANE_BIN", "crane")
OCI_BACKEND = os.getenv("OCI_BACKEND", "docker")


def run(*args, **opts):
    return subprocess.run(args, check=True, **opts)


def digest(path, algorithm="sha256"):
    h = hashlib.new(algorithm)
    with path.open("rb") as f:
        for block in iter(lambda: f.read(2**20), b""):
            h.update(block)
    return h


def inventory():
    files = json.loads((ROOT / f"{VERSION}.json").read_text())
    for path in files:
        if not re.fullmatch(r"HEAD|packed-refs|objects/pack/pack-[a-f0-9]{40}\.(pack|idx|rev)", path):
            raise ValueError(path)
    return files


def groups(files):
    packs = sorted(p for p in files if p.endswith(".pack"))
    groups = {f"pack{i:02}": [p] for i, p in enumerate(packs, 1)}
    groups["meta"] = sorted(set(files) - set(packs))
    return groups


def parts(group, paths, files):
    length = sum(int(files[p]["size"]) for p in paths)
    for i, offset in enumerate(range(0, length, CHUNK)):
        yield f"{group}-{i:03}", min(CHUNK, length - offset)


def check(path, spec):
    if (path.stat().st_size != int(spec["size"]) or
            digest(path, "md5").digest() != base64.b64decode(spec["md5Hash"])):
        raise ValueError(f"Upstream checksum mismatch: {path}")


def verify_pack(path):
    # Git pack trailers contain the SHA-1 of all preceding bytes.
    sha = hashlib.sha1()
    with path.open("rb") as src:
        length = path.stat().st_size - 20
        if length < 12 or src.read(4) != b"PACK":
            raise ValueError(f"Invalid Git pack: {path}")
        src.seek(0)
        while length:
            block = src.read(min(length, 2**20))
            if not block:
                raise EOFError("Short pack")
            sha.update(block)
            length -= len(block)
        if sha.digest() != src.read(20) or path.stem != "pack-" + sha.hexdigest():
            raise ValueError(f"Git pack checksum mismatch: {path}")


def fetch(path, spec, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    run("curl", "-fsS", "--retry", "2", "--max-time", "600",
        f"{SOURCE}{path}?generation={spec['generation']}", "-o", dest)
    check(dest, spec)


def tag(key, sha):
    if key == "pack07-000" and sha == PROBE:
        return PROBE_TAG
    return f"{VERSION}-{key}-{sha}"


def image_exists(name):
    ref = f"{IMAGE}:{name}"
    if OCI_BACKEND == "crane":
        cmd = [CRANE, "digest", ref]
    elif OCI_BACKEND == "docker":
        cmd = [DOCKER, "manifest", "inspect", ref]
    else:
        raise ValueError(f"Unsupported OCI_BACKEND: {OCI_BACKEND}")
    result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if result.returncode == 0:
        return True
    if not any(x in result.stderr.lower() for x in ("no such manifest", "manifest unknown",
                                                     "manifest_unknown", "not found", "404")):
        raise RuntimeError(f"Registry lookup failed for {ref}: {result.stderr}")
    if name == PROBE_TAG:
        raise RuntimeError(f"Cannot confirm probe: {result.stderr}")
    return False


def publish_image(path, name, resume=True):
    ref = f"{IMAGE}:{name}"
    if resume and image_exists(name):
        print("Reusing", ref)
        return
    started = time.monotonic()
    env = dict(os.environ, COPYFILE_DISABLE="1")
    if OCI_BACKEND == "crane":
        with tempfile.TemporaryDirectory() as tmp:
            layer = Path(tmp) / "layer.tar"
            run("tar", "-C", path.parent, "-cf", layer, path.name, env=env)
            run(CRANE, "append", "--platform=linux/amd64", "-f", layer, "-t", ref)
        print(f"{name}: {time.monotonic() - started:.1f}s")
        return
    if OCI_BACKEND != "docker":
        raise ValueError(f"Unsupported OCI_BACKEND: {OCI_BACKEND}")
    # Import a single tar layer without retaining BuildKit cache on the runner.
    with tempfile.TemporaryFile() as tar:
        run("tar", "-C", path.parent, "-cf", "-", path.name, stdout=tar, env=env)
        tar.seek(0)
        run(DOCKER, "import", "--platform=linux/amd64", "-", ref, stdin=tar)
    try:
        run(DOCKER, "push", ref)
        print(f"{name}: {time.monotonic() - started:.1f}s")
    finally:
        run(DOCKER, "image", "rm", ref)


def publish(files):
    manifest = {}
    # Bound disk usage to one pack or one group of metadata at a time.
    for group, paths in groups(files).items():
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for p in paths:
                fetch(p, files[p], work / p)
                if p.endswith(".pack"):
                    verify_pack(work / p)
            if group == "meta":
                for p in paths:
                    if p.endswith(".idx"):
                        with (work / p).open("rb") as index:
                            run("git", "show-index", "--object-format=sha1",
                                stdin=index, stdout=subprocess.DEVNULL)
            with (work / "stream").open("w+b") as stream:
                for p in paths:
                    with (work / p).open("rb") as src:
                        shutil.copyfileobj(src, stream)
                stream.seek(0)
                for key, size in parts(group, paths, files):
                    print("Processing", key, size, "bytes")
                    part = work / "part"
                    with part.open("wb") as dst:
                        copy_bytes(stream, dst, size)
                    sha = digest(part).hexdigest()
                    publish_image(part, tag(key, sha))
                    manifest[key] = sha
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "manifest.json"
        output.write_text(json.dumps(manifest, sort_keys=True, indent=2))
        print("Manifest SHA256", digest(output).hexdigest())
        publish_image(output, f"{VERSION}-manifest", resume=False)


def copy_bytes(src, dst, count):
    while count:
        data = src.read(min(2**20, count))
        if not data:
            raise EOFError("Truncated data")
        dst.write(data)
        count -= len(data)


def extract(name, member, target):
    ref = f"{IMAGE}:{name}"
    if OCI_BACKEND == "crane":
        with subprocess.Popen([CRANE, "export", "--platform=linux/amd64", ref, "-"],
                              stdout=subprocess.PIPE) as proc:
            found = False
            try:
                with tarfile.open(fileobj=proc.stdout, mode="r|*") as archive:
                    for info in archive:
                        if info.name.lstrip("./") != member:
                            continue
                        if found or not info.isreg():
                            raise ValueError("Unexpected layer entry")
                        src = archive.extractfile(info)
                        if src is None:
                            raise ValueError("Unexpected layer entry")
                        with src, target.open("wb") as dst:
                            shutil.copyfileobj(src, dst)
                        found = True
            finally:
                proc.stdout.close()
            if proc.wait():
                raise RuntimeError(f"crane export failed for {ref}")
            if not found:
                raise ValueError(f"Missing layer entry: {member}")
        return
    if OCI_BACKEND != "docker":
        raise ValueError(f"Unsupported OCI_BACKEND: {OCI_BACKEND}")
    had_image = subprocess.run([DOCKER, "image", "inspect", ref],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if not had_image or member == "manifest.json":
        run(DOCKER, "pull", "--platform=linux/amd64", ref)
    try:
        cid = subprocess.check_output([DOCKER, "create", "--pull=never", "--platform=linux/amd64",
                                       ref, "/unused"], text=True).strip()
        try:
            run(DOCKER, "cp", f"{cid}:/{member}", target)
            if target.is_symlink() or not target.is_file():
                raise ValueError("Unexpected layer entry")
        finally:
            run(DOCKER, "rm", cid, stdout=subprocess.DEVNULL)
    finally:
        if not had_image:
            run(DOCKER, "image", "rm", ref, stdout=subprocess.DEVNULL)


def obtain(cache, key, size, sha):
    dst = cache / key
    if dst.is_file() and dst.stat().st_size == size and digest(dst).hexdigest() == sha:
        return dst
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        part = Path(tmp) / "part"
        extract(tag(key, sha), "part", part)
        if part.stat().st_size != size or digest(part).hexdigest() != sha:
            raise ValueError(f"Invalid part: {key}")
        part.replace(dst)
    return dst


def assemble(paths, chunks, files, work):
    # Concatenate only chunks from the same group, then split at original boundaries.
    with tempfile.TemporaryFile(dir=work) as stream:
        for chunk in chunks:
            with chunk.open("rb") as src:
                shutil.copyfileobj(src, stream)
        stream.seek(0)
        for p in paths:
            out = work / p
            out.parent.mkdir(exist_ok=True, parents=True)
            with out.open("wb") as dst:
                copy_bytes(stream, dst, int(files[p]["size"]))
            check(out, files[p])
        if stream.read(1):
            raise ValueError("Trailing bytes")


def restore(files, cache, parallel, *, fsck=False):
    repo = cache / "chromium-src.git"
    if repo.exists():
        raise FileExistsError(f"Refusing to replace {repo}")
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        work = Path(tmp)
        index = work / "manifest.json"
        extract(f"{VERSION}-manifest", index.name, index)
        print("Manifest SHA256", digest(index).hexdigest())
        manifest = json.loads(index.read_text())
        expected = {k for g, paths in groups(files).items() for k, _ in parts(g, paths, files)}
        if set(manifest) != expected or not all(re.fullmatch("[a-f0-9]{64}", h) for h in manifest.values()):
            raise ValueError("Invalid snapshot manifest")
        stage = work / "mirror.git"
        run("git", "init", "--bare", "--object-format=sha1", stage)
        with concurrent.futures.ThreadPoolExecutor(parallel) as pool:
            for group, paths in groups(files).items():
                jobs = [pool.submit(obtain, cache, k, n, manifest[k]) for k, n in parts(group, paths, files)]
                assemble(paths, [job.result() for job in jobs], files, stage)
        if (stage / "HEAD").read_text().strip() != "ref: refs/heads/main":
            raise ValueError("Unexpected HEAD")
        run("git", "remote", "add", "origin", UPSTREAM, cwd=stage)
        run("git", "rev-parse", "--verify", "HEAD^{commit}", cwd=stage)
        if fsck:
            run("git", "fsck", "--full", "--no-dangling", cwd=stage)
        stage.rename(repo)
        index.replace(cache / "manifest.json")
        print("Restored bare repository:", repo)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["plan", "publish", "restore"])
    parser.add_argument("version", choices=[VERSION])
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache" / VERSION)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--fsck", action="store_true", help="run full Git object checks during restore")
    args = parser.parse_args()
    if args.fsck and args.command != "restore":
        parser.error("--fsck requires restore")
    files = inventory()
    if args.command == "publish":
        publish(files)
    elif args.command == "restore":
        restore(files, args.cache.resolve(), args.jobs, fsck=args.fsck)
    else:
        for group, paths in groups(files).items():
            for key, size in parts(group, paths, files):
                print(key, size)


if __name__ == "__main__":
    main()
