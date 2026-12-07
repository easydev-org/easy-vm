"""Guest: wamr-minimal — rootfs build, publish, and smoke, all in this one module.

Translated from the old per-artifact `wamr-minimal` workflow (prepare.py + walkthrough.py). The shared builders
live in `microvm/_lib/` (a reusable library, not `.github/`); this file is the entry that drives one
guest: build its rootfs, publish each file to its ghcr tag, then boot it on easy-hypervisor and assert.
"""
from __future__ import annotations

import asyncio
import pathlib

from ._lib.hypervisor import guest_tasks

DISTRO = "wamr-minimal"
BUILD_SCRIPT = "wamr"
BUILD_PARAM = None     # which kwarg the builder takes ("distro"/"desktop"/None)
BUILD_VALUE = None
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-wamr-minimal-kernel", "wamr-kernel"), ("rootfs-wamr-minimal-initrd.cpio", "wamr-initrd.cpio")]

# Boot recipe + assertions distilled from the old walkthrough.py, as data.
SMOKE = dict(
    args=['-machine', 'microvm,accel=kvm,acpi=on,pic=on,rtc=on,pcie=off,graphics=off', '-cpu', 'Skylake-Client-v4', '-smp', '1', '-m', '256', '-kernel', 'wamr-kernel', '-initrd', 'wamr-initrd.cpio', '-append', '/main.wasm'],
    waits=[['WAMR-COMPLEX-OK 127', '120']],           # [(console substring, seconds), ...]
    settle=5,
    screenshot=False,
    agent_exec=False,
    disk=None,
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
    return guest_tasks(DISTRO, build, OUTPUTS, SMOKE)
