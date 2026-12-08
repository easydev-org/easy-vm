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
BUILD_SCRIPT = "bootdistro"
BUILD_PARAM = 'distro'  # unified: nixos now builds from the LXC nixos/26.11 tree via bootdistro
BUILD_VALUE = 'nixos'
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
    """NixOS builds from the LXC nixos/26.11 tree via bootdistro - the same reverse-agent path as every
    other distro. No `nix` on the build host, no `nix build`: the tree is fetched, made into a disk,
    booted, and configured over the agent."""
    import importlib, sys, pathlib as _p
    sys.path.insert(0, str((_p.Path(__file__).resolve().parent / "_lib")))
    from vm import run_builder
    builder = importlib.import_module(BUILD_SCRIPT)
    await run_builder(builder, _p.Path(work), BUILD_PARAM, BUILD_VALUE)

def tasks():
    return guest_tasks(DISTRO, build, OUTPUTS, SMOKE)
