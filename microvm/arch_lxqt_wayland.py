"""Guest: arch-lxqt-wayland. Auto-generated translation of the old arch-lxqt-wayland workflow.

Old flow (one workflow per artifact): PREPARE builds the rootfs with `.github/archboot.py` and publishes it to
ghcr; INSTALL pulls it and boots it, asserting on the console. Here that is two Tasks (prepare, smoke).
"""
from __future__ import annotations

from ._common import prepare_task, smoke_task

DISTRO = "arch-lxqt-wayland"
BUILD_SCRIPT = ".github/archboot.py"
BUILD_ENV = {'DESKTOP': 'lxqt-wayland'}
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-arch-lxqt-wayland-disk", "arch.raw.zst")]
WALKTHROUGH = "prepare/arch-lxqt-wayland/walkthrough.py"


def tasks():
    return [
        prepare_task(DISTRO, BUILD_SCRIPT, BUILD_ENV, OUTPUTS),
        smoke_task(DISTRO, WALKTHROUGH, [t for t, _ in OUTPUTS], needs=("arch-lxqt-wayland-prepare",)),
    ]
