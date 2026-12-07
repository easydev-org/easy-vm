"""Guest: void-musl-minimal. Auto-generated translation of the old void-musl-minimal workflow.

Old flow (one workflow per artifact): PREPARE builds the rootfs with `.github/bootdistro.py` and publishes it to
ghcr; INSTALL pulls it and boots it, asserting on the console. Here that is two Tasks (prepare, smoke).
"""
from __future__ import annotations

from ._common import prepare_task, smoke_task

DISTRO = "void-musl-minimal"
BUILD_SCRIPT = ".github/bootdistro.py"
BUILD_ENV = {'DISTRO': 'void-musl'}
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-void-musl-minimal-disk", "void-musl.raw.zst")]
WALKTHROUGH = "prepare/void-musl-minimal/walkthrough.py"


def tasks():
    return [
        prepare_task(DISTRO, BUILD_SCRIPT, BUILD_ENV, OUTPUTS),
        smoke_task(DISTRO, WALKTHROUGH, [t for t, _ in OUTPUTS], needs=("void-musl-minimal-prepare",)),
    ]
