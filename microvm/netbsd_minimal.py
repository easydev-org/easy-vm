"""Guest: netbsd-minimal. Auto-generated translation of the old netbsd-minimal workflow.

Old flow (one workflow per artifact): PREPARE builds the rootfs with `.github/netbsd.py` and publishes it to
ghcr; INSTALL pulls it and boots it, asserting on the console. Here that is two Tasks (prepare, smoke).
"""
from __future__ import annotations

from ._common import prepare_task, smoke_task

DISTRO = "netbsd-minimal"
BUILD_SCRIPT = ".github/netbsd.py"
BUILD_ENV = {}
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-netbsd-minimal-MICROVM", "netbsd-MICROVM"), ("rootfs-netbsd-minimal-disk", "netbsd.raw.zst")]
WALKTHROUGH = "prepare/netbsd-minimal/walkthrough.py"


def tasks():
    return [
        prepare_task(DISTRO, BUILD_SCRIPT, BUILD_ENV, OUTPUTS),
        smoke_task(DISTRO, WALKTHROUGH, [t for t, _ in OUTPUTS], needs=("netbsd-minimal-prepare",)),
    ]
