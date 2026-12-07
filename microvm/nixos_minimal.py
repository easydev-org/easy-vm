"""Guest: nixos-minimal — rootfs build, publish, and smoke, all in this one module.

Translated from the old per-artifact `nixos-minimal` workflow (prepare.py + walkthrough.py). The shared builders
live in `microvm/_lib/` (a reusable library, not `.github/`); this file is the entry that drives one
guest: build its rootfs, publish each file to its ghcr tag, then boot it on easy-hypervisor and assert.
"""
from __future__ import annotations

import asyncio
import pathlib

from ._lib.tasks import guest_tasks

DISTRO = "nixos-minimal"
BUILD_SCRIPT = "nixos"
BUILD_PARAM = None     # which kwarg the builder takes ("distro"/"desktop"/None)
BUILD_VALUE = None
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-nixos-minimal-disk", "nixos.raw.zst")]

# Boot recipe + assertions distilled from the old walkthrough.py, as data.
SMOKE = dict(
    args=['-machine', 'microvm,accel=kvm,acpi=on,pic=on,rtc=on,pcie=off,graphics=off', '-cpu', 'Skylake-Client-v4', '-smp', '4', '-m', '768', '-chardev', 'socket,id=qga0,path=qga.sock,server=on,wait=off', '-device', 'virtio-serial-device', '-device', 'virtserialport,chardev=qga0,name=org.qemu.guest_agent.0', '-serial', 'file:console.log', '-drive', 'file=nixos.raw,if=none,format=raw,discard=unmap,id=target', '-device', 'virtio-blk-device,drive=target', '-netdev', 'tap,id=net0,ifname=qemutap0,script=no,downscript=no', '-device', 'virtio-net-device,netdev=net0,mac=52:54:00:56:4d:01', '-kernel', 'microvm-bzImage', '-append', 'console=ttyS0 root=/dev/vda rw rootfstype=ext4 init=/nixos-system/init pci=off'],
    waits=[['Linux version', '180']],           # [(console substring, seconds), ...]
    settle=20,
    screenshot=False,
    agent_exec=True,
    disk="nixos.raw",
)


async def build(work: pathlib.Path) -> None:
    """NixOS needs the `nix` package manager (not on the runner). Install it as a NON-ROOT user (the
    official installer refuses root), then build_rootfs+boot via run_builder. A no-daemon single-user
    install, linked into /usr/local/bin so `nix` is on PATH for the build."""
    import importlib, os, shutil, subprocess, sys, pathlib as _p
    sys.path.insert(0, str((_p.Path(__file__).resolve().parent / "_lib")))
    if not shutil.which("nix"):
        print("NIXOS: installing nix (no-daemon)", flush=True)
        subprocess.run(["sudo", "-n", "useradd", "-m", "-s", "/bin/bash", "nix"], check=False)
        subprocess.run(["sudo", "-n", "mkdir", "-p", "/nix"], check=False)
        subprocess.run(["sudo", "-n", "chown", "nix:nix", "/nix"], check=False)
        subprocess.run(["curl", "-L", "https://nixos.org/nix/install", "-o", "/tmp/install-nix.sh"], check=True)
        subprocess.run(["chmod", "+x", "/tmp/install-nix.sh"], check=True)
        subprocess.run(["sudo", "-n", "su", "-", "nix", "-c", "sh /tmp/install-nix.sh --no-daemon --yes"], check=True)
        # nix install wired to /nix + /usr/local/bin; root owns /nix afterwards
        subprocess.run(["sudo", "-n", "chown", "-R", "root:root", "/nix"], check=False)
        subprocess.run(["sudo", "-n", "mkdir", "-p", "/etc/nix"], check=False)
        subprocess.run(["sudo", "-n", "sh", "-c",
                        "printf 'build-users-group =\\nexperimental-features = nix-command flakes\\n' >> /etc/nix/nix.conf"],
                       check=False)
        nb = subprocess.run(["readlink", "-f", "/home/nix/.nix-profile/bin/nix"],
                            capture_output=True, text=True).stdout.strip()
        if nb:
            subprocess.run(["sudo", "-n", "ln", "-sf", nb, "/usr/local/bin/nix"], check=False)
        # the build runs as this (non-root) user; let it read/write the store the installer made as nix
        subprocess.run(["sudo", "-n", "chmod", "-R", "a+rwX", "/nix"], check=False)
    from vm import run_builder
    builder = importlib.import_module(BUILD_SCRIPT)
    await run_builder(builder, _p.Path(work), BUILD_PARAM, BUILD_VALUE)

def tasks():
    return guest_tasks(DISTRO, build, OUTPUTS, SMOKE)
