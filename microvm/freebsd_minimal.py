"""Guest: freebsd-minimal — rootfs build, publish, and smoke, all in this one module.

Translated from the old per-artifact `freebsd-minimal` workflow (prepare.py + walkthrough.py). The shared builders
live in `microvm/_lib/` (a reusable library, not `.github/`); this file is the entry that drives one
guest: build its rootfs, publish each file to its ghcr tag, then boot it on easy-hypervisor and assert.
"""
from __future__ import annotations

import asyncio
import pathlib

from ._lib.hypervisor import SMOKE_TASK  # shared smoke-task factory

DISTRO = "freebsd-minimal"
BUILD_SCRIPT = "freebsd"
BUILD_PARAM = None     # which kwarg the builder takes ("distro"/"desktop"/None)
BUILD_VALUE = None
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-freebsd-minimal-disk", "freebsd.raw.zst")]

# Boot recipe + assertions distilled from the old walkthrough.py, as data.
SMOKE = dict(
    args=['-machine', 'microvm,accel=kvm,acpi=off,pic=on,rtc=on,pcie=off,graphics=off', '-cpu', 'Skylake-Client-v4', '-smp', '2', '-m', '1024', '-chardev', 'socket,id=qga0,path=qga.sock,server=on,wait=off', '-device', 'virtio-serial-device', '-device', 'virtserialport,chardev=qga0,name=org.qemu.guest_agent.0', '-serial', 'file:console.log', '-drive', 'file=freebsd.raw,if=none,format=raw,discard=unmap,id=target', '-device', 'virtio-blk-device,drive=target', '-global', 'virtio-mmio.force-legacy=false', '-netdev', 'tap,id=net0,ifname=qemutap0,script=no,downscript=no', '-device', 'virtio-net-device,netdev=net0,mac=52:54:00:56:4d:01', '-kernel', 'freebsd-kern.bin', '-append', 'console=comconsole vfs.root.mountfrom=ufs:/dev/vtbd0'],
    waits=[['FreeBSD', '180']],           # [(console substring, seconds), ...]
    settle=20,
    screenshot=False,
    agent_exec=True,
    disk="freebsd.raw",
)


async def build(work: pathlib.Path) -> None:
    """Run this guest's builder; it writes the compressed disk(s) named in OUTPUTS into `work`."""
    import sys, importlib, asyncio
    from pathlib import Path
    work = Path(work)
    lib = Path(__file__).resolve().parent / "_lib"
    sys.path.insert(0, str(lib))      # builders use plain `import seedboot`, `import agentboot`
    builder = importlib.import_module(BUILD_SCRIPT)
    if BUILD_PARAM in ("distro", "desktop"):
        r = builder.build(work, BUILD_VALUE)
    else:
        r = builder.build(work)
    if asyncio.iscoroutine(r):
        await r

def tasks():
    return SMOKE_TASK(DISTRO, build, OUTPUTS, SMOKE)
