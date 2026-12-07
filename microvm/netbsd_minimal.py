"""Guest: netbsd-minimal — rootfs build, publish, and smoke, all in this one module.

Translated from the old per-artifact `netbsd-minimal` workflow (prepare.py + walkthrough.py). The shared builders
live in `microvm/_lib/` (a reusable library, not `.github/`); this file is the entry that drives one
guest: build its rootfs, publish each file to its ghcr tag, then boot it on easy-hypervisor and assert.
"""
from __future__ import annotations

import asyncio
import pathlib

from ._lib.tasks import guest_tasks

DISTRO = "netbsd-minimal"
BUILD_SCRIPT = "netbsd"
BUILD_PARAM = None     # which kwarg the builder takes ("distro"/"desktop"/None)
BUILD_VALUE = None
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-netbsd-minimal-MICROVM", "netbsd-MICROVM"), ("rootfs-netbsd-minimal-disk", "netbsd.raw.zst")]

# Boot recipe + assertions distilled from the old walkthrough.py, as data.
SMOKE = dict(
    args=['-machine', 'microvm,accel=kvm,acpi=off,pic=off,rtc=on,pcie=off,graphics=off', '-cpu', 'Skylake-Client-v4', '-smp', '2', '-m', '1024', '-chardev', 'socket,id=qga0,path=qga.sock,server=on,wait=off', '-device', 'virtio-serial-device', '-device', 'virtserialport,chardev=qga0,name=org.qemu.guest_agent.0', '-serial', 'file:console.log', '-drive', 'file=netbsd.raw,if=none,format=raw,discard=unmap,id=target', '-device', 'virtio-blk-device,drive=target', '-global', 'virtio-mmio.force-legacy=false', '-netdev', 'tap,id=net0,ifname=qemutap0,script=no,downscript=no', '-device', 'virtio-net-device,netdev=net0,mac=52:54:00:56:4d:01', '-kernel', 'netbsd-MICROVM', '-append', 'root=ld0a console=com rw'],
    waits=[['NetBSD', '180']],           # [(console substring, seconds), ...]
    settle=20,
    screenshot=False,
    agent_exec=True,
    disk="netbsd.raw",
)


async def build(work: pathlib.Path) -> None:
    """Run this guest's builder (build_rootfs+boot for nixos, main for freebsd, build otherwise)."""
    import importlib, sys
    sys.path.insert(0, str((__import__("pathlib").Path(__file__).resolve().parent / "_lib")))
    from vm import run_builder
    builder = importlib.import_module(BUILD_SCRIPT)
    await run_builder(builder, __import__("pathlib").Path(work), BUILD_PARAM, BUILD_VALUE)

def tasks():
    return guest_tasks(DISTRO, build, OUTPUTS, SMOKE)
