"""Guest: arch-plasma-bigscreen. Auto-generated translation of the old arch-plasma-bigscreen workflow.

Old flow (one workflow per artifact): PREPARE builds the rootfs with `.github/archboot.py` and publishes it to
ghcr; INSTALL pulls it and boots it, asserting on the console. Here that is two Tasks (prepare, smoke).
"""
from __future__ import annotations

from ._common import prepare_task, smoke_task

DISTRO = "arch-plasma-bigscreen"
BUILD_SCRIPT = ".github/archboot.py"
BUILD_ENV = {'DESKTOP': 'plasma-bigscreen'}
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-arch-plasma-bigscreen-disk", "arch.raw.zst")]
WALKTHROUGH = "prepare/arch-plasma-bigscreen/walkthrough.py"


def tasks():
    return [
        prepare_task(DISTRO, BUILD_SCRIPT, BUILD_ENV, OUTPUTS),
        smoke_task(DISTRO, WALKTHROUGH, [t for t, _ in OUTPUTS], needs=("arch-plasma-bigscreen-prepare",)),
    ]
