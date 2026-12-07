"""Guest: ubuntu-minimal. Auto-generated translation of the old ubuntu-minimal workflow.

Old flow (one workflow per artifact): PREPARE builds the rootfs with `.github/bootdistro.py` and publishes it to
ghcr; INSTALL pulls it and boots it, asserting on the console. Here that is two Tasks (prepare, smoke).
"""
from __future__ import annotations

from ._common import prepare_task, smoke_task

DISTRO = "ubuntu-minimal"
BUILD_SCRIPT = ".github/bootdistro.py"
BUILD_ENV = {'DISTRO': 'ubuntu'}
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-ubuntu-minimal-disk", "ubuntu.raw.zst")]
WALKTHROUGH = "prepare/ubuntu-minimal/walkthrough.py"


def tasks():
    return [
        prepare_task(DISTRO, BUILD_SCRIPT, BUILD_ENV, OUTPUTS),
        smoke_task(DISTRO, WALKTHROUGH, [t for t, _ in OUTPUTS], needs=("ubuntu-minimal-prepare",)),
    ]
