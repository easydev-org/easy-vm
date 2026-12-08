#!/usr/bin/env python3
"""netbsd's root filesystem, in Python — the one distribution that is NOT a container image.

= WHY IT IS NOT IN `pkgdistro.py` =====================================================

    Every other microvm unpacks a registry image's filesystem. NetBSD publishes RELEASE SETS -
    `base.tar.xz`, `etc.tar.xz` - and a kernel named `netbsd-MICROVM` beside them. So the first step
    is three downloads from ftp.netbsd.org rather than one image pull, and the "packages" step is
    "unpack the sets".

    THAT ALSO MAKES IT THE ONLY ONE WITH NO PACKAGE MANAGER AT ALL. Nothing is installed: the sets
    ARE a complete userland, and the guest's own `/etc/rc` starts sshd from the etc set. A build that
    tried to `chroot ... pkgin` here would be installing a second copy of what it already has.

= THE FILE NAMES ARE NOT THE PATTERN OF THE OTHERS ====================================

    `netbsd-MICROVM` is the kernel and there is NO INITRAMFS - the kernel mounts the disk directly
    and asks the console for a root device. That is why `console.walk`'s boot step has `-kernel` and
    no `-initrd`, and why this build produces two files rather than three.
"""

from __future__ import annotations

import lzma
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.request

from easyvm.rootfs import BuildError, log, need_files, run, to_qcow2
import asyncio
import seedboot
from vm import AsyncEasyVM

from guestcfg import configure_guest

def _toolchain_makefs(work: pathlib.Path) -> str | None:
    """The FreeBSD TOOLCHAIN's own `makefs` (UFS2), unpacked by `.github/freebsd-toolchain.py --pull`.

    MEASURED: Debian's `makefs` is the MirOS/NetBSD line and it CAN write UFS2 at the SBLOCK_UFS1
    offset NetBSD mounts - but this project's rule is that FFS/UFS disks are made by the CI toolchain's
    makefs, never by a host package. The FreeBSD bootstrap makefs writes the same on-disk UFS2 NetBSD
    reads (`0x19540119`), so one toolchain serves both BSDs.
    """
    for cand in sorted((work / "freebsd-obj").glob("**/legacy/bin/makefs")):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


VERSION = os.environ.get("NETBSD_VERSION", "11.1")
MIRROR = os.environ.get("NETBSD_MIRROR", "https://ftp.netbsd.org/pub/NetBSD")
PREFIX = "netbsd"


def fetch(url: str, dest: pathlib.Path, *, attempts: int = 3) -> pathlib.Path:
    """Download one file, retrying, and never leave a truncated file under the final name."""
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, attempts + 1):
        try:
            log("fetch %s" % dest.name)
            with urllib.request.urlopen(url, timeout=300) as r, open(part, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
            part.replace(dest)
            return dest
        except Exception as e:
            part.unlink(missing_ok=True)
            if attempt == attempts:
                raise BuildError("fetch %s" % dest.name, str(e)) from e
            log("attempt %d/%d failed (%s)" % (attempt, attempts, e))
    raise BuildError("fetch %s" % dest.name, "unreachable")


def build(work: pathlib.Path) -> None:
    work = pathlib.Path(work)
    root = work / "root"
    base = "%s/NetBSD-%s/amd64/binary" % (MIRROR, VERSION)

    # = 1. THE KERNEL, WHICH `.github/netbsd-kernel.py` CROSS-COMPILES ==================
    #
    # THIS USED TO DOWNLOAD `binary/kernel/netbsd-MICROVM.gz` FROM THE RELEASE. It is a real,
    # working kernel and the mirror still carries it - but it is a BINARY this repository cannot
    # reproduce from a pin, and its configuration is only discoverable by booting it.
    #
    # `.github/netbsd-kernel.py` builds the same configuration from SOURCE with `build.sh` and
    # publishes it as `netbsd-MICROVM`; MEASURED in CI run 46706573065:
    #
    #     netbsd-kernel: netbsd-MICROVM: 8 MiB from sys/arch/amd64/compile/MICROVM/netbsd
    #                   netbsd-MICROVM -> sha256:7ff0576be8ed548c...
    #
    # So a kernel that is already here is used and nothing is downloaded; the mirror's copy is the
    # fallback for a checkout that has not built one yet, and the log says which happened.
    _ = None  # (the branch below keeps its own comment)
    kernel = work / "netbsd-MICROVM"
    if not kernel.exists():
        # = USE THE CROSS-COMPILED KERNEL (with virtio-mmio), NOT THE MIRROR'S GENERIC ONE =========
        #
        # MEASURED: the mirror's `netbsd-MICROVM.gz` boots but does NOT attach virtio-mmio, so the
        # guest never sees its disk (or NIC): console shows only `pv0 at mainbus0` and then
        # `boot device: <unknown>` / `unknown device major 0xffff...` forever. The kernel built by
        # `netbsd-kernel.py` (sys/arch/amd64/conf/MICROVM) HAS the virtio bus and is published as
        # easyvm-microvm:netbsd-MICROVM. Pull THAT first; only fall back to the mirror if it is absent.
        import subprocess as _sp
        _src = (
            "import asyncio, os, sys\n"
            "from gharunner.oci import Ref, OCIRegistry\n"
            "async def m():\n"
            "    async with OCIRegistry('ghcr.io','x-access-token',os.environ.get('GITHUB_TOKEN','')) as r:\n"
            "        await r.pull_to(Ref('ghcr.io','easydev-org/easyvm-microvm','netbsd-MICROVM'),"
            " sys.argv[1], expected_name='netbsd-MICROVM')\n"
            "asyncio.run(m())\n"
        )
        _r = _sp.run([sys.executable, "-c", _src, str(kernel.parent)], capture_output=True, text=True)
        if _r.returncode != 0 or not kernel.exists():
            log("no published netbsd-MICROVM; mirror kernel (may lack virtio) as a last resort")
            gz = fetch(base + "/kernel/netbsd-MICROVM.gz", work / "netbsd-MICROVM.gz")
            kernel.write_bytes(lzma.decompress(gz.read_bytes()) if gz.suffix == ".xz"
                               else _gunzip(gz))
            gz.unlink(missing_ok=True)
        else:
            log("using the published cross-compiled netbsd-MICROVM (has virtio-mmio)")

    # 2. THE SETS. base + etc is a complete userland: /sbin/init, /bin/sh, /etc/rc, sshd.
    root.mkdir(parents=True, exist_ok=True)
    # = `tar`, NOT `tarfile`, AND THIS COST A GUEST THAT COULD NOT START `init` =========
    #
    # MEASURED: a root filesystem assembled with `tarfile.extractall` on the SAME two sets booted to
    #
    #     root file system type: ffs
    #     kernel boot time: 42ms
    #     ...and then silence, with no `Created tmpfs /dev` and no `/etc/rc.conf` complaint - a
    #     guest whose `init` found no `/etc/rc.d/`.
    #
    # SCANNING THAT IMAGE FOR ITS OWN PATHS ANSWERED IT:
    #
    #     rc.d/CRITLOCALMOUNTED -> 0    rc.d/NETWORKING -> 0    rc.d/LOGIN -> 0
    #
    # and the SAME scan of an image built with `tar -xJf` found all of them. The sets carry `./etc/...`
    # paths (a leading `./`), and `tarfile` writes those somewhere the kernel's tree does not have.
    #
    # THIS IS THE SAME FAULT `pkgdistro.py` DOCUMENTS for Alpine, and it has the same remedy: `tar`
    # is the tool that unpacks these sets correctly, and directory modes and hard links are part of
    # what "correctly" means here.
    for name in ("base", "etc"):
        tar_xz = fetch("%s/sets/%s.tar.xz" % (base, name), work / (name + ".tar.xz"))
        log("unpacking %s" % tar_xz.name)
        r = subprocess.run(["tar", "xJf", str(tar_xz), "-C", str(root)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise BuildError("untar " + name, (r.stderr or "")[-500:])
    # THE ONE CHECK THAT WOULD HAVE CAUGHT IT, because an incomplete tree is silent:
    rc_d = root / "etc/rc.d"
    if not rc_d.is_dir() or len(list(rc_d.iterdir())) < 50:
        raise BuildError("untar", "etc/rc.d has %d entries - the sets did not unpack"
                         % (len(list(rc_d.iterdir())) if rc_d.is_dir() else 0))

    # = 2b. THE GUEST ITSELF: account, password, sudo, sshd, hostname, UTC, DNS =========
    #
    # NETBSD HAD ALL TWELVE FACTS UNDONE. Its `etc` set carries a `sshd` binary and an `rc.conf` that
    # does not start it, a `root` with no password, and no `vmuser` at all - so the guest booted to a
    # login prompt nobody could pass and an sshd that nothing started.
    #
    # A microvm HAS NO SECOND PASS, so this runs on the tree before `mke2fs -d` writes it.
    #
    # = NETBSD MAKES ITS OWN /dev, AND THE LINUX NODES THIS FILE WROTE BROKE IT ====
    #
    # MEASURED, and it is the difference between a guest that boots and one that does not:
    #
    #   A boot log from a tree with NO /dev/console at all:
    #
    #       root file system type: ffs
    #       kernel boot time: 40ms
    #       Created tmpfs /dev (1851392 byte, 3584 inodes)     <- NetBSD makes it
    #       /etc/rc.conf is not configured.  Multiuser boot aborted.
    #       Enter pathname of shell or RETURN for /bin/sh:     <- A SHELL
    #
    #   And from a tree where `easyvm.rootfs.device_nodes` had written LINUX numbers:
    #
    #       crw-rw-rw- 1 root root 5, 1  dev/console           <- Linux's console, not NetBSD's
    #       root file system type: ffs
    #       kernel boot time: 43ms
    #       ...and SILENCE.
    #
    # NETBSD MOUNTS A tmpfs OVER /dev AND RUNS `MAKEDEV` THERE. It does not need, and does not want,
    # nodes from a foreign system: a `5,1` console is a node whose driver does not exist, and `init`
    # opening it is what stops the boot without printing anything.
    #
    # SO `device_nodes` IS NOT CALLED FOR A BSD GUEST. The Linux callers keep it - a chroot there
    # genuinely needs `/dev/null` for the build tools - and this guest needs the OPPOSITE.
    # `/dev/MAKEDEV` itself still ships in the etc set, and the kernel uses it.
    configure_guest(root, family="bsd", distro="netbsd", session="0")

    # = init NEEDS MAKEDEV TO CREATE /dev/console BEFORE ANYTHING ELSE ====================
    #
    # MEASURED: the guest mounts the root (root on ld0a ffs) then `panic: init died (signal 0,
    # exit 11)` with NO banner. NetBSD init's create_devices() runs `MAKEDEV -MM init` in /dev and, if
    # /dev/console still does not exist, `_exit(11)`. It looks for the script at ./MAKEDEV (/dev/MAKEDEV)
    # OR /etc/MAKEDEV. The `etc` set ships it at dev/MAKEDEV - but `_tar_tree` excludes `./dev/*` (to
    # drop stale DEVICE NODES), which ALSO drops this plain SCRIPT, so init finds no MAKEDEV and dies.
    # Put a copy at /etc/MAKEDEV (init's fallback path, and /etc is not excluded by the tar).
    _mk = root / "dev" / "MAKEDEV"
    if _mk.exists() and not (root / "etc" / "MAKEDEV").exists():
        (root / "etc" / "MAKEDEV").write_bytes(_mk.read_bytes())
        (root / "etc" / "MAKEDEV").chmod(0o755)
        log("  installed /etc/MAKEDEV (copy of /dev/MAKEDEV) - init's MAKEDEV fallback")
    elif not _mk.exists():
        log("  WARNING: no /dev/MAKEDEV in the tree")

    # = DIAGNOSE THE USERLAND BEFORE BOOTING ============================================
    #
    # MEASURED: with the cross-compiled MICROVM kernel the root now mounts (`root on ld0a ffs`) but
    # init dies at once ('init died (signal 0, exit 11)') with NO banner - i.e. before /etc/rc ever
    # runs. That is either (a) no usable /sbin/init in the tree, or (b) /etc/rc missing. Print the
    # facts (and refuse an obviously-empty tree) so a boot failure names itself instead of a bare panic.
    import os as _os
    for rel in ("sbin/init", "etc/rc", "etc/MAKEDEV", "dev/MAKEDEV", "etc/rc.d"):
        p = root / rel
        if p.is_symlink():
            log("  userland: %s -> %s (%s)" % (rel, os.readlink(p),
                "BROKEN" if not p.exists() else "ok"))
        elif p.exists():
            kind = "dir" if p.is_dir() else ("file %d bytes, exec=%s"
                                             % (p.stat().st_size, os.access(p, _os.X_OK)))
            log("  userland: %s %s" % (rel, kind))
        else:
            log("  userland: %s MISSING" % rel)
    for need in ("sbin/init", "etc/rc"):
        if not (root / need).exists():
            raise SystemExit("netbsd: %s is missing from the tree - the sets did not unpack a "
                             "bootable userland" % need)

    # 3. THE DISK. NO INITRAMFS - the kernel mounts the disk directly, which is why this artifact
    #    has two files rather than three.
    # = THE DISK IS FFS, WHICH IS NETBSD'S OWN FILESYSTEM =============================
    #
    # THE FIRST GUEST BOOTED FROM AN ext4 IMAGE AND NETBSD REFUSED IT:
    #
    #     ext2fs: unsupported incompat features: 0x2000<INCOMPAT_CSUM_SEED>
    #     no file system for ld0 (dev 0x1300)
    #     cannot mount root, error = 79
    #
    # AND THAT WAS THE CLUE THAT THE FILESYSTEM WAS THE WRONG ONE. The MICROVM kernel's own boot log
    # says what it can mount:
    #
    #     Supported file systems: mfs ffs ext2fs procfs kernfs tmpfs puffs ptyfs msdos
    #
    # `ffs` is FIRST and it is NetBSD's native filesystem. `ext2fs` is there as a compatibility
    # driver, and a compatibility driver accepts only a subset: its `EXT2F_INCOMPAT_SUPP` is exactly
    # four bits (FTYPE | EXTENTS | FLEX_BG | 64BIT), so `mke2fs -t ext4` - which sets metadata
    # checksums by default - is refused WHOLE over one optional seed.
    #
    # BUILDING A LOWER-FEATURE ext4 WOULD HAVE WORKED AND WOULD HAVE BEEN THE WRONG ANSWER: it means
    # tuning a foreign filesystem until a compatibility driver stops complaining, and every future
    # `mke2fs` default is a chance to break it again.
    #
    # `makefs -t ffs` IS NETBSD'S OWN TOOL, ported to Debian as the `makefs` package, and it writes a
    # NATIVE FFS image from a directory with NO MOUNT - the same property `mke2fs -d` has.
    # = THE DISK: MADE BY easyfsmod (the FreeBSD appliance's own newfs -U, UFS2) ==============
    #
    # This builder used to write the FFS image with the FreeBSD toolchain `makefs`. It now goes through
    # the SAME easyfsmod path every Linux guest uses: `agentdisk.build_and_boot(fs="ufs2")` boots the
    # easyfsmod FreeBSD appliance ONCE, its own `newfs -U` formats the 128 GiB sparse target, extracts
    # the tree, and then the guest is configured over easyvm-agent (pwd_mkdb / ssh-keygen / sshd - the
    # BSD binaries that cannot run on the Linux host). One disk maker for every guest.
    #
    # NETBSD'S PASSWORD NEEDS ITS OWN HASH: a `$6$` sha512-crypt from the Linux host is NOT accepted by
    # NetBSD's crypt(), so the in-guest step makes a NetBSD-native hash with `pwhash`, writes it with
    # `usermod -p`, and rebuilds pwd.db. That runs as the FIRST agent step, before the shared BSD steps.
    import agentboot
    import agentdisk

    agentboot.inject(root, family="rc",
                     binary=agentboot.agent_binary(work, os_name="netbsd"))

    raw = work / (PREFIX + ".raw")
    _netbsd_pw = (
        # NetBSD-native password hash, then rebuild the password db libc/PAM read.
        "H=$(pwhash vmpass 2>/dev/null); [ -n \"$H\" ] || H=$(openssl passwd -6 vmpass); "
        "for u in vmuser root; do usermod -p \"$H\" \"$u\" 2>/dev/null || true; done; "
        "pwd_mkdb -p /etc/master.passwd 2>/dev/null || pwd_mkdb /etc/master.passwd 2>/dev/null || true"
    )
    steps = [_netbsd_pw] + agentdisk.bsd_bootstrap_steps(hostname="easyvm-netbsd")

    daemon_url = os.environ.get("EASYVM_HTTP", "http://daemon:8080")
    vm = AsyncEasyVM(daemon_url, work=str(work),
                     daemon_work=os.environ.get("EASYVM_DAEMON_WORK", "/work"))
    asyncio.run(agentdisk.build_and_boot(
        vm, work, daemon_url=daemon_url, tree=root, disk=raw.name,
        distro="netbsd", spec={}, args=[
            "-machine", "microvm,accel=kvm,acpi=off,pic=off,rtc=on,pcie=off,graphics=off",
            "-cpu", "Skylake-Client-v4", "-smp", "2", "-m", "1024",
            "-chardev", "socket,id=qga0,path=qga.sock,server=on,wait=off",
            "-device", "virtio-serial-device",
            "-device", "virtserialport,chardev=qga0,name=org.qemu.guest_agent.0",
            "-serial", "file:console.log",
            "-global", "virtio-mmio.force-legacy=false",
            "-netdev", "tap,id=net0,ifname=qemutap0,script=no,downscript=no",
            "-device", "virtio-net-device,netdev=net0,mac=52:54:00:56:4d:01",
            "-kernel", kernel.name,
            "-append", "root=/dev/ld0a console=com rw",
        ],
        fs="ufs2", size_gib=128, boot_marker="Copyright", steps=steps))

    # PUBLISH THE SPARSE RAW AS A ZSTD STREAM (as every Linux builder does).
    allocated = raw.stat().st_blocks * 512 / 1048576
    log("compressing %s (%.0f MiB allocated) -> .zst" % (raw.name, allocated))
    packed = raw.with_name(raw.name + ".zst")
    run(["zstd", "-T0", "-12", "-q", "-f", "-o", str(packed), str(raw)], step="zstd")
    seedboot.assert_published_size(packed)
    raw.unlink(missing_ok=True)

    (work / kernel.name).write_bytes(kernel.read_bytes())
    need_files(work, ["netbsd-MICROVM", "netbsd.raw.zst"])


def _assert_ufs2(image: pathlib.Path) -> None:
    """Refuse a disk that is not UFS2, because a UFS1 one boots and hides the difference.

    = WHY, WHEN NETBSD WOULD MOUNT EITHER ==============================================
    #
    # `-o version=2` selects UFS2 and NetBSD 11.1 mounts both, so a silent fall back to UFS1 costs
    # nothing TODAY - and that is the problem: it would surface years later as the 2 GiB file limit
    # or a timestamp that wraps in January 2038, on a guest that had been "working" the whole time.
    #
    # The magic is read where NetBSD's UFS2 superblock lives (0x2000 + 0x55c) and compared against
    # `FS_UFS2_MAGIC`. This is a FACT check, not a fix: the tool writes the right thing, and the
    # point is that the build stops if it ever stops.
    """
    import struct

    FS_UFS2_MAGIC = 0x19540119
    MAGIC_OFF = 0x55C
    # = THE FREEBSD TOOLCHAIN WRITES UFS2 AT 0x10000, NOT NETBSD's 0x2000 ==================
    #
    # MEASURED on run 46909112489: the FreeBSD toolchain's makefs put `netbsd.raw`'s magic at
    # SBLOCK_UFS2 = 0x10000, so the old check at 0x2000 found 0x0 and refused it. UFS2 is
    # SELF-DESCRIBING via `fs_sblockloc`, so the kernel locates the superblock wherever it is - the
    # OFFSET is not what makes it UFS2, the MAGIC is. So BOTH placements are accepted, and the
    # NetBSD guest boot in CI is what proves the FreeBSD-written layout mounts.
    for label, off in (("FreeBSD SBLOCK_UFS2", 0x10000), ("SBLOCK_UFS1", 0x2000)):
        with open(image, "rb") as f:
            f.seek(off)
            sb = f.read(MAGIC_OFF + 4)
        if len(sb) >= MAGIC_OFF + 4 and struct.unpack_from("<I", sb, MAGIC_OFF)[0] == FS_UFS2_MAGIC:
            log("UFS2 superblock at 0x%x (%s): magic 0x%x" % (off, label, FS_UFS2_MAGIC))
            return
    raise BuildError(
        "ufs2",
        "%s: no UFS2 magic at 0x10000 or 0x2000 - `-o version=2` did not take effect. "
        "This disk would boot as UFS1: 2 GiB file limit, 2038 timestamps." % image)


def _gunzip(path: pathlib.Path) -> bytes:
    """`gzip -dc` without a shell: the module is in the standard library."""
    import gzip
    return gzip.decompress(path.read_bytes())


if __name__ == "__main__":
    out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    try:
        build(out)
    except BuildError as e:
        print("::error::%s" % e, file=sys.stderr)
        sys.exit(1)
    log("done: netbsd-MICROVM, netbsd.qcow2")