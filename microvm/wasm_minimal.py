"""Guest: wasm-minimal. Auto-generated translation of the old wasm-minimal workflow.

Old flow (one workflow per artifact): PREPARE builds the rootfs with `.github/wasm.py` and publishes it to
ghcr; INSTALL pulls it and boots it, asserting on the console. Here that is two Tasks (prepare, smoke).
"""
from __future__ import annotations

from ._common import prepare_task, smoke_task

DISTRO = "wasm-minimal"
BUILD_SCRIPT = ".github/wasm.py"
BUILD_ENV = {}
# (ghcr tag, file the build produces) - one tag per file
OUTPUTS = [("rootfs-wasm-minimal-kernel", "wasm-kernel")]
WALKTHROUGH = "prepare/wasm-minimal/walkthrough.py"


def tasks():
    return [
        prepare_task(DISTRO, BUILD_SCRIPT, BUILD_ENV, OUTPUTS),
        smoke_task(DISTRO, WALKTHROUGH, [t for t, _ in OUTPUTS], needs=("wasm-minimal-prepare",)),
    ]
