#!/usr/bin/env python3
"""easyvm — build a guest disk with an APPLIANCE, running INSIDE `easyfsmod:<os>`.

THIS SCRIPT RUNS IN THE easyfsmod RUNTIME IMAGE (that is where qemu + the appliance disk/kernel +
the `easyfsmod` library live). It is launched by `.github/agentdisk.py` with

    docker run --rm --device /dev/kvm --volumes-from "$HOSTNAME" \\
        ghcr.io/easydev-org/easyfsmod:debian \\
        python3 <work>/.github/fsmod_make.py --work <work> --tree tree.tar \\
                --out disk.raw --fs ext4 --size-gib 128

= WHAT IT DOES, AND WHAT IT DELIBERATELY DOES NOT =====================================

It boots a small APPLIANCE microvm (debian for ext4/btrfs/xfs, freebsd for ufs2), attaches the fresh
TARGET disk as the second virtio-blk device, and:
    1. `mkfs` the target with the appliance's OWN newfs/mkfs (never a host tool),
    2. `mount` the target,
    3. PUT a tar of the guest tree into the appliance (`PUT /file`) and `tar -xf` it into the mount,
    4. `umount`.

IT RUNS NO COMMAND THAT BELONGS TO THE GUEST. It does not chroot the target, does not run the target's
`useradd`/package manager/`ssh-keygen`. Those need the target's OWN kernel, so they run on the guest's
FIRST BOOT, driven step by step over easyvm-agent HTTP (see `.github/agentdisk.py`). This script only
populates the filesystem with files, which is exactly `mke2fs -d` did before - except the mkfs and the
copy are done by the appliance's own kernel instead of a host binary.

= WHY A TAR AND NOT 15,000 PUTS ========================================================

easyvm-agent's `/file` streams the request body to disk with no size cap, so ONE `PUT /file` carries
the whole tree as a tar and one `tar -xf` in the appliance expands it. The appliance kernel extracts
it; nothing is copied file-by-file over HTTP.
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess


def main() -> int:
    ap = argparse.ArgumentParser(prog="fsmod_make.py")
    ap.add_argument("--work", required=True, help="the shared work dir (visible to the appliance)")
    ap.add_argument("--tree", required=True, help="a tar of the guest tree (files only)")
    ap.add_argument("--out", required=True, help="the disk to create")
    ap.add_argument("--fs", required=True, help="ext4 | btrfs | xfs | ufs | ufs2")
    ap.add_argument("--size-gib", type=int, default=128)
    a = ap.parse_args()

    work = pathlib.Path(a.work)
    tree = pathlib.Path(a.tree)
    out = pathlib.Path(a.out)
    if not tree.exists():
        raise SystemExit("fsmod_make: no tree tar at %s" % tree)

    from easyfsmod import Editor

    # = THE TARGET IS A BLANK DISK OF THE FINAL SIZE ====================================
    #
    # `mkfs` makes a filesystem the size of the DEVICE it is given, so the device must already be the
    # final 128 GiB - otherwise a small fs would be written and the guest would have to grow it on
    # boot. A sparse file is the size without the bytes: `qemu-img create -f raw` writes no blocks.
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    subprocess.run(["qemu-img", "create", "-f", "raw", str(out), "%dG" % a.size_gib], check=True)

    # THE APPLIANCE'S OWN KERNEL + mkfs/mount/extract do the filesystem work. `Editor` finds its
    # local appliance under $EASYFSMOD_APPLIANCE_DIR/<os> in the runtime image.
    with Editor(str(work), fs=a.fs) as ed:
        ed.open(out, format="raw")
        ed.mkfs()                       # appliance mkfs/ext4 or newfs/UFS2 on the target
        ed.mount()                      # the appliance mounts the target at /mnt
        # PUT the tar in CHUNKS, then concatenate + extract with the APPLIANCE's own tar. A single
        # write of a 100-700 MiB tar overflows the agent connection (Broken pipe / Connection reset,
        # MEASURED on debian/fedora/ubuntu trees). 24 MiB chunks stay well under the wire limit.
        CHUNK = 8 * 1024 * 1024
        parts = []
        total = 0
        with open(tree, "rb") as f:
            i = 0
            while True:
                chunk = f.read(CHUNK)
                if not chunk:
                    break
                # write INTO THE TARGET (mounted at /mnt, 128 GiB) - the appliance's /tmp is tiny and
                # ran out ("no space left on device"). Keep temp files under /mnt/.evm-tmp, extract
                # into /mnt, then remove them, so nothing extra ships in the guest's root.
                part = "/mnt/.evm-tmp.part%05d" % i
                ed.agent.write(part, chunk)
                parts.append(part)
                total += len(chunk)
                i += 1
        print("fsmod_make: pushed %d chunk(s), %d MiB total" % (len(parts), total >> 20))
        code, log = ed.run("cat /mnt/.evm-tmp.part* > /mnt/.evm-tree.tar && rm -f /mnt/.evm-tmp.part* "
                           "&& tar -xf /mnt/.evm-tree.tar -C /mnt && rm -f /mnt/.evm-tree.tar")
        if code != 0:
            raise SystemExit("fsmod_make: tar -xf into /mnt failed (%d): %s" % (code, log[-2000:]))
        ed.umount()

    print("fsmod_make: wrote %s (%d GiB, %s) from %s"
          % (out.name, a.size_gib, a.fs, tree.name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
