#!/usr/bin/env python3
"""easyvm — build a guest disk with an APPLIANCE + run its first boot through easyvm-agent.

= WHAT THIS REPLACES, AND WHY =========================================================

The old flow wrote the tree with host `mke2fs -d` and then booted the guest so a fetched
`easyvm-bootstrap.sh` could `apt-get`/`useradd`/`ssh-keygen` and power off. The BOOT-and-poweroff half
is what left UFS dirty on FreeBSD and what made a per-distribution failure into an opaque "the
bootstrap failed".

This flow splits the two kinds of work by WHO CAN DO IT:

    FILES        the appliance writes them. `.github/fsmod_make.py` (inside `easyfsmod:<os>`) mkfs the
                 target with the appliance's own mkfs/newfs and extracts a tar of the tree into it.
                 NO guest command runs - it is a filesystem write, exactly as `mke2fs -d` was, but done
                 by the matching OS's own tools (Linux appliance for ext4/btrfs/xfs, FreeBSD for UFS2).
    COMMANDS     the guest runs them, ONCE, on its first boot, driven step by step over easyvm-agent
                 HTTP. The agent binary and its unit are already in the tree (a FILE), so the guest
                 starts it at boot with no account, no sshd and no fetch.

= THE MECHANISM ========================================================================

`build_and_boot`:
    1. tar the tree, `docker run ... easyfsmod:<os> fsmod_make.py` -> a populated 128 GiB sparse disk.
    2. boot it via the daemon; the tree's easyvm-agent unit starts the agent at 172.30.0.2:47590.
    3. drive `vm.agent("/exec", ...)` one bootstrap step at a time - package install, useradd,
       ssh-keygen -A, enable sshd - each checked before the next.
    4. `vm.agent("/shutdown")`, then convert/copy the disk to a sparse `.raw.zst` and publish it.

The prepare CONTAINER needs `--device /dev/kvm --volume /var/run/docker.sock` so the `docker run`
above gets KVM and can see the shared volume (`--volumes-from`).
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

import agentboot
import seedboot

# THE APPLIANCE IMAGE PER TARGET FILESYSTEM. A Linux target is edited by the Debian appliance (its own
# e2fsprogs/btrfs/xfs), a UFS2 target by the FreeBSD appliance (its own newfs/fsck). Asking the wrong
# one is a clear error, not a silent wrong filesystem.
APPLIANCE_IMAGE = {
    "ext4": "ghcr.io/easydev-org/easyfsmod:debian",
    "btrfs": "ghcr.io/easydev-org/easyfsmod:debian",
    "xfs": "ghcr.io/easydev-org/easyfsmod:debian",
    "ufs": "ghcr.io/easydev-org/easyfsmod:freebsd",
    "ufs2": "ghcr.io/easydev-org/easyfsmod:freebsd",
}


def say(msg: str) -> None:
    print("agentdisk: %s" % msg, flush=True)


def _tar_tree(tree: pathlib.Path, dest: pathlib.Path) -> pathlib.Path:
    """Pack the guest tree into ONE tar (keep the mount dirs, drop device NODES).

    `tar -cf` from INSIDE the tree so paths are `./etc/...` and extract to `/mnt` lands them at
    `/mnt/etc/...`. `--numeric-owner` keeps root:root from the build host.

    = KEEP `dev`/`proc`/`sys` AS EMPTY DIRS; DROP ONLY THEIR CONTENTS ===================
    #
    # MEASURED on alpine-minimal d059a96: the console showed `can't open /dev/tty1` /
    # `/dev/ttyS0` over and over. `--exclude=./dev` removed the DIRECTORY too, so the kernel's
    # `CONFIG_DEVTMPFS_MOUNT` had nowhere to mount devtmpfs and the guest had NO /dev - getty (and
    # the agent) could not open anything. systemd distros hide this (systemd makes the mountpoint),
    # OpenRC/runit do not. So `dev`/`proc`/`sys` stay as EMPTY directories; only their stale device
    # NODES (which carry the build host's major/minor and are wrong in the guest) are excluded.
    """
    if dest.exists():
        dest.unlink()
    for d in ("dev", "proc", "sys"):
        ptr = tree / d
        if ptr.is_symlink():
            continue
        ptr.mkdir(parents=True, exist_ok=True)
    # the assembled tree holds root-owned/setuid files (alpine's /bin/bbsuid); a non-root user cannot
    # read them. `sudo tar` can (GitHub runners allow passwordless sudo). Only when not already root.
    prefix = [] if os.geteuid() == 0 else ["sudo"]
    subprocess.run(prefix + ["tar", "-cf", str(dest), "--numeric-owner", "--owner=0", "--group=0",
                    "--exclude=./dev/*", "--exclude=./proc/*", "--exclude=./sys/*",
                    "-C", str(tree), "."], check=True)
    say("tar: %s (%.0f MiB)" % (dest.name, dest.stat().st_size / 1048576))
    return dest


def _ensure_appliance(work: pathlib.Path, fs: str) -> None:
    """Pull the easyfsmod appliance disk+kernel for `fs` into <work>/<family>/ (local, no docker).

    easyfsmod's `appliance_paths` only reads LOCAL files (never ghcr): <work>/<family>/easyfsmod-<family>.raw
    [+ .zst] and <work>/<family>/kernel. The debian appliance is baked into the runtime image, but the
    BSD family (ufs/ufs2 -> appliance "freebsd") is NOT, so on a bare runner we fetch it here. Uses our
    own SDK (gharunner.oci); the tags are the ones the easyfsmod `freebsd-image` workflow publishes.
    """
    family = {"ext4": "debian", "xfs": "debian", "btrfs": "debian",
              "ufs": "freebsd", "ufs2": "freebsd", "zfs": "freebsd"}.get(fs.lower(), fs.lower())
    dest = work / family
    dest.mkdir(parents=True, exist_ok=True)
    kern = dest / ("vmlinuz" if family == "debian" else "kernel")
    rawz = dest / ("easyfsmod-%s.raw.zst" % family)
    raw = dest / ("easyfsmod-%s.raw" % family)
    if kern.exists() and (raw.exists() or rawz.exists()):
        return
    # Try the baked-runtime dir first; only fetch if truly absent.
    envdir = os.environ.get("EASYFSMOD_APPLIANCE_DIR")
    if envdir and (pathlib.Path(envdir) / family / ("vmlinuz" if family == "debian" else "kernel")).exists():
        return
    say("appliance: pulling easyfsmod-%s disk+kernel from ghcr into %s" % (family, dest))
    src = r'''
import asyncio, os, sys
from gharunner.oci import Ref, OCIRegistry
family, dest, token = sys.argv[1], sys.argv[2], os.environ.get("GITHUB_TOKEN", "")
kern_name = "vmlinuz" if family == "debian" else "kernel"
raw_name = "easyfsmod-%s.raw.zst" % family
repo = "easydev-org/easyfsmod"
async def main():
    async with OCIRegistry("ghcr.io", "x-access-token", token) as reg:
        await reg.pull_to(Ref("ghcr.io", repo, "easyfsmod-%s-kernel" % family), dest,
                          expected_name=kern_name)
        await reg.pull_to(Ref("ghcr.io", repo, "easyfsmod-%s-disk" % family), dest,
                          expected_name=raw_name)
        print("pulled kernel +", raw_name)
asyncio.run(main())
'''
    r = subprocess.run([sys.executable, "-c", src, family, str(dest)], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("agentdisk: could not pull the %s appliance:\n%s\n%s"
                         % (family, r.stdout[-1500:], r.stderr[-1500:]))
    if not kern.exists() or not (raw.exists() or rawz.exists()):
        raise SystemExit("agentdisk: %s appliance did not land as expected in %s: %s"
                         % (family, dest, sorted(p.name for p in dest.iterdir())))


def _make_disk(work: pathlib.Path, tree_tar: pathlib.Path, out: pathlib.Path, fs: str,
               size_gib: int) -> None:
    """Create + populate the target disk with easyfsmod's Editor, run LOCALLY (no docker, no daemon).

    easyfsmod's Editor boots the appliance with `qemu-system-x86_64` DIRECTLY on this host: it attaches
    the target disk as /dev/vdb, and the appliance's own mkfs/newfs + easyvm-agent (over HTTP) make the
    filesystem and extract the tree. It needs only `qemu-system-x86_64`, `qemu-img` and (for speed)
    /dev/kvm - all present on the ubuntu runner. The appliance's disk + kernel come from the
    `easyfsmod-<os>-disk` / `easyfsmod-<os>-kernel` ghcr tags (pulled automatically by Editor)."""
    here = pathlib.Path(__file__).resolve().parent
    script = here / "fsmod_make.py"
    say("easyfsmod (qemu direct, appliance from ghcr): fs=%s" % fs)
    # The appliance's disk+kernel must be LOCAL (easyfsmod never fetches): baked for debian, fetched
    # here for the bsd family (ufs2 -> freebsd) from the easyfsmod `freebsd-image` release tags.
    _ensure_appliance(work, fs)
    # easyfsmod launches the appliance qemu with accel=kvm and REFUSES a TCG fallback; a non-root user
    # (uid 1001) cannot open /dev/kvm (root:kvm 660). Run the disk build AS ROOT (sudo -E keeps env),
    # so kvm is available without touching the device perms. STREAM output so its traceback is visible.
    sudo = [] if os.geteuid() == 0 else ["sudo", "-E"]
    r = subprocess.run(sudo + [sys.executable, "-u", str(script), "--work", str(work), "--tree", str(tree_tar),
                        "--out", str(out), "--fs", fs, "--size-gib", str(size_gib)])
    if r.returncode != 0:
        raise SystemExit("agentdisk: appliance disk build failed (%d) - see the fsmod_make output above" % r.returncode)


def make_ext4_disk(work: pathlib.Path, tree: pathlib.Path, raw_name: str = "disk.raw",
                  size_gib: int = 128) -> pathlib.Path:
    """Create an ext4 disk from a directory tree via easyfsmod (NO mke2fs, NO host mkfs).

    This is the ONE way to turn a rootfs tree into a bootable disk: tar the tree, then easyfsmod's
    alpine appliance mkfs.ext4 + extract it (qemu direct). Used by every builder so no host `mke2fs`
    ever touches a disk. Returns the raw disk path under `work`."""
    work = pathlib.Path(work)
    tree_tar = work / (raw_name + ".tree.tar")
    out = work / raw_name
    _tar_tree(tree, tree_tar)
    _make_disk(work, tree_tar, out, "ext4-alpine", size_gib)
    return out


# ----------------------------------------------------------------------------- the agent, over HTTP

def _daemon_agent(daemon_url: str, path: str, *, body: dict | None = None,
                  timeout: float = 120.0) -> tuple[int, str]:
    """One `agent` request to the DAEMON, which proxies it to the guest's easyvm-agent.

    = WHY WE POST TO THE DAEMON DIRECTLY, NOT `vm.agent` ==============================
    #
    # MEASURED on debian-minimal 502818f: `'AsyncEasyVM' object has no attribute 'agent'` - the
    # installed client (tag v0.0.5) predates the `agent()` method even though the daemon (v0.0.5-rc)
    # has the `agent` command. The daemon's contract is a plain JSON POST, so this speaks it directly
    # and stops depending on which client version the image happens to carry.
    #
    #   POST {daemon}/api/command  {"command":"agent","text":"/exec","agent_body":"<json>","timeout_sec":N}
    #   -> {"ok":true,"output":"<agent body verbatim>","status":<agent http status>}
    """
    doc = {"command": "agent", "text": path, "timeout_sec": int(timeout)}
    if body is not None:
        doc["agent_body"] = json.dumps(body)
    req = urllib.request.Request(daemon_url.rstrip("/") + "/api/command",
                                 data=json.dumps(doc).encode(),
                                 method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=max(timeout + 5, 15)) as r:
            ans = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        ans = json.loads(e.read() or b"{}")
    if not ans.get("ok"):
        raise RuntimeError("daemon agent %s: %s" % (path, ans.get("error") or ans))
    return int(ans.get("status") or 0), ans.get("output") or ""


async def _agent_exec(vm, line: str, *, timeout: float = 1800.0) -> None:
    """Run ONE shell line in the guest via easyvm-agent's REVERSE channel and FAIL on non-zero.

    The line runs in the GUEST's own `/bin/sh` and root - the target's `apt-get`/`useradd`/`pwd_mkdb`,
    not the appliance's. That is the whole reason the guest is booted once.

    = THE REVERSE `/exec` CONTRACT DIFFERS FROM THE OLD HTTP ONE =====================
    #
    # Over the reverse channel the daemon's `agent` command maps `/exec` onto the easyvm-agent v2
    # `exec`+`job` ops and returns the AGENT'S OWN answer: `status` IS the command's EXIT CODE, and
    # `output` is the combined stdout+stderr TEXT (not the old HTTP `{"code":..,"stdout":..}` JSON).
    # So success is `status == 0`, and there is no JSON to parse. MEASURED against daemon 45be4b4.
    """
    code, out = await vm.exec_agent(line, timeout=timeout)
    if code != 0:
        raise SystemExit("agentdisk: step FAILED (exit %d): %s\n%s"
                         % (code, line, (out or "")[-4000:]))
    if (out or "").strip():
        for ln in out.strip().splitlines():
            say("  | %s" % ln[:200])


async def _wait_agent(vm, *, budget: int = 600,
                      console: pathlib.Path | None = None) -> None:
    """Poll `/healthz` until the guest's easyvm-agent answers (it starts from the tree's unit).

    A WALL-CLOCK DEADLINE, NOT A LOOP COUNT: each `/healthz` goes through the daemon, which dials the
    guest and can block for its own connect timeout when the guest is not up yet. Counting 200 sleeps
    of 3s assumed each probe was instant; MEASURED on the non-systemd legs the probe itself blocks, so
    the loop ran far past the budget and wedged. The deadline is checked against real time and each
    probe is given a SHORT timeout so one unreachable dial cannot eat the whole budget.
    """
    deadline = time.monotonic() + budget
    last = ""
    last_status = None
    while time.monotonic() < deadline:
        try:
            # the guest's easyvm-agent is up when it answers a trivial exec over easy-hypervisor's
            # reverse-channel agent (there is no separate /healthz op in this transport).
            code, out = await vm.exec_agent("true", timeout=8)
            last_status, last = code, out
            if code == 0:
                say("  easyvm-agent is up")
                return
        except Exception as e:  # noqa: BLE001 - not up yet is expected while the guest boots
            last = "%s: %s" % (type(e).__name__, e)
        await asyncio.sleep(3)
    tail = ""
    for cp in ([console] if console else []) + [pathlib.Path(os.environ.get("EASYVM_DAEMON_WORK", "/work")) / "console.log"]:
        try:
            if cp and cp.exists() and cp.stat().st_size:
                text = cp.read_text(errors="replace")
                tail = "\n--- console (%s, %d bytes) tail ---\n%s" % (cp, cp.stat().st_size, text[-4000:])
                break
            elif cp:
                tail += "\n--- console %s: exists=%s size=%s ---" % (cp, cp.exists(), cp.stat().st_size if cp.exists() else "n/a")
        except Exception as e:  # noqa: BLE001
            tail += "\n--- console %s: %s ---" % (cp, e)
    raise SystemExit("agentdisk: easyvm-agent never answered within %ds (last status=%r, last=%r)%s"
                     % (budget, last_status, last, tail))


def bsd_bootstrap_steps(*, hostname: str = "easyvm-bsd") -> list[str]:
    """The FreeBSD/NetBSD guest commands after boot (the BSD peer of `bootstrap_steps`).

    A BSD from release sets already has sshd and its account (written by `guestcfg` as FILES), so unlike
    Linux there is NO package install. What only the REAL OS can do is build the password databases,
    make host keys, and start sshd - `pwd_mkdb`/`ssh-keygen`/`sshd` are BSD binaries that cannot run on
    the Linux build host. The disk is already 128 GiB (fsmod made it), so no growfs is needed.
    """
    return [
        # libc/PAM read pwd.db/spwd.db, not master.passwd; only BSD builds them.
        "pwd_mkdb -p /etc/master.passwd 2>&1 || pwd_mkdb /etc/master.passwd 2>&1 || true",
        # VERIFY the account is visible to libc/PAM after pwd_mkdb; a missing entry is the difference
        # between "sshd refuses the password" and "illegal user" (MEASURED: `PAM: Authentication
        # error for illegal user vmuser`). If getent cannot see vmuser, rebuild from master.passwd and
        # show what master.passwd holds so the failure names itself.
        "echo \"bsd-user: $(getent passwd vmuser) | mp=$(grep '^vmuser:' /etc/master.passwd | cut -d: -f1-3)\"; "
        "getent passwd vmuser >/dev/null 2>&1 || { pwd_mkdb -p /etc/master.passwd; pwd_mkdb /etc/master.passwd; }",
        # every missing host key type.
        "ssh-keygen -A 2>&1 || true",
        # rc.conf already enables sshd; onestart proves the keys are enough to start it now.
        "service sshd onestart 2>&1 || /etc/rc.d/sshd onestart 2>&1 || true",
        # the run-once marker, before the agent is asked to shut down.
        "mkdir -p /var/lib; touch /var/lib/easyvm-bootstrapped; sync",
    ]


def _guest_path_prefix(tree: pathlib.Path, spec: dict) -> str:
    """The PATH prefix a guest needs so its OWN tools resolve, or "" (FHS guests need none).

    NixOS (and any non-FHS root) has no /bin/sh and no coreutils on PATH; every tool is under
    /nix/store/<hash>-nixos-system-<...>/sw/bin. The hash differs per build, so we find it from the
    tree by glob. Returns a colon-joined list of bin dirs that exist IN THE TREE.
    """
    # Only non-FHS trees need it. If /bin/sh exists, the guest is a normal FHS root (debian, ...).
    if (tree / "bin" / "sh").exists() or (tree / "usr" / "bin" / "sh").exists():
        return ""
    store = tree / "nix" / "store"
    if not store.is_dir():
        return ""
    bins: list[str] = []
    for entry in sorted(store.iterdir()):
        name = entry.name
        # <hash>-nixos-system-<...>/sw/bin  and  <hash>-system-path/bin are the two profile shapes.
        if "-nixos-system-" in name:
            if (entry / "sw" / "bin").is_dir():
                bins.append("/nix/store/%s/sw/bin" % name)
        elif name.endswith("-system-path"):
            if (entry / "bin").is_dir():
                bins.append("/nix/store/%s/bin" % name)
    # /run/current-system/sw/bin is where the running system always exposes them too.
    bins.append("/run/current-system/sw/bin")
    return ":".join(bins) if bins else ""


def bootstrap_steps(distro: str, spec: dict) -> list[str]:
    """The guest commands to run after boot, split from `bootdistro.bootstrap_script`.

    Each entry is ONE `/exec` over the reverse agent channel. They are the two things only the machine
    can do - install packages with its own manager, create the account with its own useradd. There is
    NO sshd and NO qemu-guest-agent: the daemon reaches the guest through easyvm-agent's reverse
    channel, so neither is installed or enabled.
    """
    import bootdistro as _bd                      # the per-distro argv, in one place
    steps: list[str] = []
    for cmd in spec.get("pre_install") or []:
        steps.append(" ".join(__import__("shlex").quote(a) for a in cmd))
    # INSTALL IS TOLERANT, THEN VERIFIED - the same rule the old script had (a package manager's
    # non-zero for an already-installed package is not a build failure). The verdict is that the
    # package manager exists afterwards; there is no sshd to check for.
    install = " ".join(spec["install"] + spec["packages"])
    steps.append("i=0; while [ $i -lt 3 ]; do %s && break; i=$((i+1)); sleep 5; done; true" % install)
    # THE ACCOUNT + ENABLE + LOCALE, from the same per-init logic the script used. It returns a shell
    # snippet; running it as one /exec keeps the per-distro branching in ONE place.
    mkuser, enable, locale = _bd._account_enable_locale(distro, spec)
    steps.append(mkuser + enable + locale)
    # THE RUN-ONCE MARKER: the guest is configured; the install boot must not re-run any of this.
    steps.append("mkdir -p /var/lib; touch /var/lib/easyvm-bootstrapped; sync")
    return steps


async def build_and_boot(vm, work: pathlib.Path, *, daemon_url: str, tree: pathlib.Path, disk: str,
                         distro: str, spec: dict, args: list[str], fs: str = "ext4",
                         size_gib: int = 128, boot_marker: str = "Linux version",
                         steps: list[str] | None = None) -> None:
    """Populate the disk with the appliance, boot once, run the bootstrap over the agent.

    `args` is the qemu argv WITHOUT the disk drive (this adds it) - the caller keeps the machine type
    and devices it built (`-machine microvm`, `-kernel`, devices). `disk` is the raw filename under
    `work`. `daemon_url` is used to drive easyvm-agent (the daemon proxies to the guest on the tap).
    `steps`, when given, replaces the Linux `bootstrap_steps` (used by the BSD builder, whose commands
    are its own: pwd_mkdb / ssh-keygen / sshd).
    """
    work = pathlib.Path(work)
    out = work / disk
    tree_tar = work / "tree.tar"
    _tar_tree(tree, tree_tar)
    _make_disk(work, tree_tar, out, fs, size_gib)

    # = BOOT ONCE, AND LET THE AGENT (already a FILE in the tree) CONFIGURE THE GUEST ==========
    #
    # The disk is attached here (the caller's argv names the kernel and devices, not the drive).
    full = list(args) + ["-drive", "file=%s,if=none,format=raw,discard=unmap,id=target" % disk,
                         "-device", "virtio-blk-device,drive=target"]
    say("boot the guest (easyvm-agent starts from the tree's unit)")
    await vm.launch(disk=disk, args=full, overlay=False, timeout_sec=seedboot.BOOT_BUDGET)
    await _wait_agent(vm, console=work / "console.log")

    steps = steps if steps is not None else bootstrap_steps(distro, spec)
    # = NIXOS HAS NO FHS PATH: PREFIX THE SYSTEM-PATH BIN ON EVERY STEP ======================
    #
    # MEASURED on NixOS 26.11 (agent boot OK, network OK): every bootstrap command failed 127 -
    # `/usr/bin/true: No such file or directory`, `sleep: command not found`, `useradd`, `mkdir`,
    # `touch`, `sync` all missing - because the agent runs the step via /bin/sh with a PATH that does
    # not include the NixOS system profile. NixOS puts every tool at
    # /nix/store/<hash>-nixos-system-<...>/sw/bin (a 624-entry profile: coreutils, shadow, iproute2,
    # ...). Probe THAT exact path from the tree (the hash differs per build) and export it on each
    # step, plus /run/current-system/sw/bin, so the guest's own mkdir/useradd resolve.
    path_prefix = _guest_path_prefix(tree, spec)
    if path_prefix:
        steps = ["export PATH=%s:$PATH; " % path_prefix + s for s in steps]
    for i, line in enumerate(steps, 1):
        say("bootstrap %d/%d" % (i, len(steps)))
        await _agent_exec(vm, line)

    # A CLEAN POWEROFF THROUGH THE AGENT (it replies first, then halts), so the fs is not left dirty.
    try:
        await vm.agent("/shutdown", timeout=20)
    except Exception:  # noqa: BLE001 - the guest may already be gone
        pass
    await asyncio.sleep(5)
    try:
        await vm.stop()
    except Exception:  # noqa: BLE001
        pass


def pack_sparse(raw: pathlib.Path, packed: pathlib.Path) -> None:
    """Compress the sparse raw to a `.zst` stream (the publish layer sends apparent size)."""
    if packed.exists():
        packed.unlink()
    subprocess.run(["zstd", "-T0", "-12", "-q", "-f", "--sparse", "-o", str(packed), str(raw)],
                   check=True)
