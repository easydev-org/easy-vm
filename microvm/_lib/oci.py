#!/usr/bin/env python3
"""Pull/push guest artifacts to ghcr by tag (the registry I/O used by prepare and smoke).

    python3 -m microvm._lib.oci --work /work --tags microvm-bzImage rootfs-alpine-minimal-disk ...

Reads GITHUB_TOKEN from the environment. Writes `<work>/<local-name>` for each tag; `.zst` names are
decompressed to their plain `.raw` (the layer is a zstd stream, per bootdistro.py). Best-effort: a
missing tag prints WARN and continues, so the probe reports per-guest SKIP rather than dying.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request

REG = "https://ghcr.io"
REPO_PATH = "easydev-org/easyvm-microvm"

# tag -> local filename under --work
DEFAULT = [
    ("microvm-bzImage",                "microvm-bzImage"),
    ("rootfs-alpine-minimal-disk",     "alpine.raw.zst"),
    ("rootfs-debian-minimal-disk",     "debian.raw.zst"),
    ("freebsd-kern.bin",               "freebsd-kern.bin"),
    ("rootfs-freebsd-minimal-disk",    "freebsd.raw.zst"),
    ("rootfs-netbsd-minimal-MICROVM",  "netbsd-MICROVM"),
    ("rootfs-netbsd-minimal-disk",     "netbsd.raw.zst"),
    ("rootfs-unikraft-minimal-kernel", "unikraft-kernel"),
]


def _get(url: str, headers: dict) -> bytes:
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=240).read()


def _token() -> str:
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    q = REG + "/token?scope=" + urllib.parse.quote("repository:%s:pull" % REPO_PATH)
    return json.loads(_get(q, {"Authorization": "Bearer " + tok}))["token"]


def pull(tag: str, out: str, tok: str) -> None:
    h = {"Authorization": "Bearer " + tok,
         "Accept": ("application/vnd.oci.image.manifest.v1+json,"
                    "application/vnd.docker.distribution.manifest.v2+json")}
    man = json.loads(_get(f"{REG}/v2/{REPO_PATH}/manifests/{tag}", h))
    with open(out, "wb") as f:
        for layer in man["layers"]:
            f.write(_get(f"{REG}/v2/{REPO_PATH}/blobs/{layer['digest']}", h))
    print("pulled %s -> %s (%d bytes)" % (tag, out, os.path.getsize(out)), flush=True)



def _push_token(repo: str, pull_token: str) -> str:
    """A registry token that may push to `repo` (the GHCR token endpoint exchanges the GitHub token)."""
    scope = urllib.parse.quote("repository:%s:pull,push" % repo)
    return json.loads(_get(REG + "/token?scope=" + scope,
                           {"Authorization": "Bearer " + pull_token}))["token"]


def push_file(tag: str, path: str, *, repo: str, token: str) -> None:
    """Publish one local file to its ghcr tag via the OCI Distribution API - PURE STDLIB, no easyvm
    client, no oras. One layer (the file) + a tiny config; a re-push of an unchanged file is deduped by
    the registry (the blob already exists). Works for any OCI registry (ghcr.io, docker.io, ...)."""
    import hashlib
    auth = {"Authorization": "Bearer " + _push_token(repo, token)}
    data = open(path, "rb").read()
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    size = len(data)

    def _req(method, url, body=None, headers=None):
        h = dict(auth)
        if headers:
            h.update(headers)
        req = urllib.request.Request(url, data=body, method=method, headers=h)
        return urllib.request.urlopen(req, timeout=600)

    # 1) blob upload: POST a session, then PUT the bytes at the returned Location (monolithic).
    with _req("POST", f"{REG}/v2/{repo}/blobs/uploads/", body=b"") as r:
        location = r.headers["Location"]
    sep = "&" if "?" in location else "?"
    with _req("PUT", f"{location}{sep}digest={urllib.parse.quote(digest)}", body=data,
              headers={"Content-Type": "application/octet-stream"}) as r:
        r.read()

    # 2) config blob (empty JSON) + manifest that references the config and the file layer.
    cfg = b"{}"
    cfg_digest = "sha256:" + hashlib.sha256(cfg).hexdigest()
    with _req("POST", f"{REG}/v2/{repo}/blobs/uploads/", body=b"") as r:
        cloc = r.headers["Location"]
    csep = "&" if "?" in cloc else "?"
    with _req("PUT", f"{cloc}{csep}digest={urllib.parse.quote(cfg_digest)}", body=cfg,
              headers={"Content-Type": "application/octet-stream"}) as r:
        r.read()

    import os as _os
    manifest = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "config": {"mediaType": "application/vnd.oci.empty.v1+json",
                   "digest": cfg_digest, "size": len(cfg)},
        "layers": [{"mediaType": "application/vnd.oci.image.layer.v1.tar+gzip",
                    "digest": digest, "size": size,
                    "annotations": {"org.opencontainers.image.title": _os.path.basename(path)}}],
    }
    mbody = json.dumps(manifest).encode()
    with _req("PUT", f"{REG}/v2/{repo}/manifests/{tag}", body=mbody,
              headers={"Content-Type": "application/vnd.oci.image.manifest.v1+json"}) as r:
        r.read()
    print("pushed %s -> %s (%d bytes)" % (path, tag, size), flush=True)


def walk_filename(tag: str) -> str:
    """The filename the WALK expects, from the ghcr tag. Keeps the puller in sync with make-artifacts.

        microvm-bzImage                  -> microvm-bzImage
        freebsd-kern.bin                 -> freebsd-kern.bin
        rootfs-<g>-minimal-disk          -> <g>.raw.zst
        rootfs-<g>-minimal-kernel        -> <g>-kernel
        rootfs-<g>-minimal-MICROVM       -> <g>-MICROVM
        rootfs-wamr-minimal-initrd.cpio  -> wamr-initrd.cpio
    """
    if tag in ("microvm-bzImage", "freebsd-kern.bin"):
        return tag
    if tag.startswith("rootfs-"):
        rest = tag[len("rootfs-"):]
        # THE ARCH DESKTOP ARTIFACTS all publish their disk as `rootfs-arch-<variant>-disk`, and EVERY
        # arch walk (i3/gnome/sway/... and the bare `arch-minimal`) boots it as `arch.raw.zst`. Without
        # this branch the puller wrote the file under its tag name, so the walk found no `arch.raw.zst`
        # and, worse, the run that pulled the *minimal* tag booted a console guest for a desktop leg.
        if rest.startswith("arch-") and rest.endswith("-disk"):
            return "arch.raw.zst"
        # rest = "<guest>-minimal-<suffix>"
        if "-minimal-" in rest:
            guest, suffix = rest.split("-minimal-", 1)
            if suffix == "disk":
                return "%s.raw.zst" % guest
            if suffix == "kernel":
                return "%s-kernel" % guest
            return "%s-%s" % (guest, suffix)   # MICROVM, initrd.cpio, ...
    return tag


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/work")
    ap.add_argument("--keep-zst", action="store_true",
                    help="leave .zst streams compressed (a walk that unpacks them itself)")
    ap.add_argument("--guest", default="all",
                    help="linux|freebsd|netbsd|unikraft|desktop|all - pulls only that guest's files")
    ap.add_argument("--tags", nargs="*", default=None,
                    help="explicit tag names to pull (overrides --guest)")
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)

    # per-guest file sets: pull ONLY what the probe will boot, so a 128 GiB sparse disk that is
    # decompressed densely cannot fill the runner (the disks are sparse; see the --sparse note below).
    GUEST_FILES = {
        "linux":    ["microvm-bzImage", "rootfs-alpine-minimal-disk"],
        "desktop":  ["microvm-bzImage"],   # reuses alpine.raw pulled by linux
        "daemon":   ["microvm-bzImage", "rootfs-alpine-minimal-disk"],
        "freebsd":  ["freebsd-kern.bin", "rootfs-freebsd-minimal-disk"],
        "netbsd":   ["rootfs-netbsd-minimal-MICROVM", "rootfs-netbsd-minimal-disk"],
        "unikraft": ["rootfs-unikraft-minimal-kernel"],
    }
    if a.tags:
        names = a.tags
    elif a.guest == "all":
        names = []
        for g in ("linux", "freebsd", "netbsd", "unikraft"):  # desktop reuses linux's files
            names += GUEST_FILES[g]
    else:
        names = GUEST_FILES.get(a.guest, [])

    tag2local = dict((t, l) for t, l in DEFAULT)
    tok = _token()
    for tag in names:
        dst = os.path.join(a.work, walk_filename(tag2local.get(tag, tag)))
        try:
            pull(tag, dst, tok)
        except Exception as e:  # noqa: BLE001
            print("WARN pull %s: %s" % (tag, e), flush=True)

    # The disks are 128 GiB SPARSE raws published as a `zstd --sparse` stream (see agentdisk.
    # pack_sparse). Decompress with --sparse or the holes are written as real zeroes and fill the
    # runner's disk (MEASURED: a plain `zstd -d` of the freebsd disk exhausts a 14 GB runner).
    if a.keep_zst:
        return 0
    for fn in os.listdir(a.work):
        if fn.endswith(".zst"):
            src = os.path.join(a.work, fn)
            dst = src[:-4]
            subprocess.run(["zstd", "-d", "--sparse", "--force", src, "-o", dst], check=True)
            os.unlink(src)
            alloc = os.stat(dst).st_blocks * 512
            print("decompressed (sparse) %s -> %s (%d MiB allocated of %d GiB apparent)"
                  % (src, dst, alloc >> 20, os.stat(dst).st_size >> 30), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
