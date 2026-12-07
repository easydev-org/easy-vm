"""Guest: arch-plasma-bigscreen — rootfs build, publish, and smoke, all in this one module.

Translated from the old per-artifact `arch-plasma-bigscreen` workflow (prepare.py + walkthrough.py). The shared builders
live in `microvm/_lib/` (a reusable library, not `.github/`); this file is the entry that drives one
guest: build its rootfs, publish each file to its ghcr tag, then boot it on easy-hypervisor and assert.
"""
from __future__ import annotations

import asyncio
import pathlib

from ._lib.tasks import guest_tasks

DISTRO = "arch-plasma-bigscreen"
BUILD_SCRIPT = "archboot"
BUILD_PARAM = 'desktop'     # which kwarg the builder takes ("distro"/"desktop"/None)
BUILD_VALUE = 'plasma-bigscreen'
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-arch-plasma-bigscreen-disk", "arch.raw.zst")]

# Boot recipe + assertions distilled from the old walkthrough.py, as data.
SMOKE = dict(
    args=['-machine', 'microvm,accel=kvm,acpi=on,pic=on,rtc=on,pcie=on,graphics=off', '-cpu', 'Skylake-Client-v4', '-smp', '4', '-m', '1536', '-chardev', 'socket,id=qga0,path=qga.sock,server=on,wait=off', '-device', 'virtio-serial-device', '-device', 'virtserialport,chardev=qga0,name=org.qemu.guest_agent.0', '-device', 'virtio-vga,xres=1024,yres=768', '-audiodev', 'none,id=snd0', '-device', 'ich9-intel-hda', '-device', 'hda-duplex,audiodev=snd0', '-drive', 'file=arch.raw,if=none,format=raw,discard=unmap,id=target', '-device', 'virtio-blk-device,drive=target', '-netdev', 'tap,id=net0,ifname=qemutap0,script=no,downscript=no', '-device', 'virtio-net-device,netdev=net0,mac=52:54:00:56:4d:01', '-kernel', 'microvm-bzImage', '-append', 'console=ttyS0 root=/dev/vda rw rootfstype=ext4'],
    waits=[['login', '180'], ['vmuser', '180'], ['ARCH-SESSION-STARTING: plasma-bigscreen', '300']],           # [(console substring, seconds), ...]
    settle=35,
    screenshot=True,
    agent_exec=False,
    disk=None,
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
