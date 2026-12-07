"""Guest: wasm-minimal — rootfs build, publish, and smoke, all in this one module.

Translated from the old per-artifact `wasm-minimal` workflow (prepare.py + walkthrough.py). The shared builders
live in `microvm/_lib/` (a reusable library, not `.github/`); this file is the entry that drives one
guest: build its rootfs, publish each file to its ghcr tag, then boot it on easy-hypervisor and assert.
"""
from __future__ import annotations

import asyncio
import pathlib

from ._lib.tasks import guest_tasks

DISTRO = "wasm-minimal"
BUILD_SCRIPT = "wasm"
BUILD_PARAM = None     # which kwarg the builder takes ("distro"/"desktop"/None)
BUILD_VALUE = None
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-wasm-minimal-kernel", "wasm-kernel")]

# Boot recipe + assertions distilled from the old walkthrough.py, as data.
SMOKE = dict(
    args=['-machine', 'microvm,accel=kvm,acpi=off,pic=on,rtc=on,pcie=off,graphics=off', '-cpu', 'Skylake-Client-v4', '-smp', '1', '-m', '128', '-kernel', 'wasm-kernel', '-append', 'console=ttyS0'],
    waits=[['run() via wasm3 = 127', '180'], ['WASM3-OK', '30']],           # [(console substring, seconds), ...]
    settle=5,
    screenshot=False,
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
