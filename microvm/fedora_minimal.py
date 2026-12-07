"""Guest: fedora-minimal. Auto-generated translation of the old fedora-minimal workflow.

Old flow (one workflow per artifact): PREPARE builds the rootfs with `.github/bootdistro.py` and publishes it to
ghcr; INSTALL pulls it and boots it, asserting on the console. Here that is two Tasks (prepare, smoke).
"""
from __future__ import annotations

from ._common import prepare_task, smoke_task

DISTRO = "fedora-minimal"
BUILD_SCRIPT = ".github/bootdistro.py"
BUILD_ENV = {'DISTRO': 'fedora'}
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-fedora-minimal-disk", "fedora.raw.zst")]
WALKTHROUGH = "prepare/fedora-minimal/walkthrough.py"


def tasks():
    return [
        prepare_task(DISTRO, BUILD_SCRIPT, BUILD_ENV, OUTPUTS),
        smoke_task(DISTRO, WALKTHROUGH, [t for t, _ in OUTPUTS], needs=("fedora-minimal-prepare",)),
    ]
