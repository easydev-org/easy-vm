"""Guest: hello — a ZERO-EXTERNAL-DEPENDENCY leg.

It exists to prove the pipeline end to end without any of the heavy dependencies: no easyvm client, no
easy-hypervisor, no rootfs builder, no chroot. Its one job writes a small text file and publishes it to
a ghcr tag with the pure-stdlib OCI client (`microvm._lib.oci.push_file`). If this artifact appears in
the registry, dispatch + prepare + publish all work with nothing but Python's standard library.
"""
from __future__ import annotations

import asyncio
import pathlib

DISTRO = "hello"
OUTPUTS = [("rootfs-hello-artifact", "hello.txt")]


async def build(work: pathlib.Path) -> None:
    """Write a tiny artifact. No builder, no VM - just bytes on disk."""
    work = pathlib.Path(work)
    (work / "hello.txt").write_text(
        "hello from easy-vm\n"
        "this artifact was produced and published with ZERO external dependencies\n"
        "no easyvm client, no easy-hypervisor, no rootfs builder\n"
    )


def tasks():
    from gharunner.plan import Task, Job
    # ONE task, no deps: publish the file to ghcr with pure-stdlib OCI.
    code = (
        "import asyncio, os\n"
        "from pathlib import Path\n"
        "from microvm.hello import build, OUTPUTS\n"
        "from microvm._lib.oci import push_file\n"
        "work = Path(os.environ['EASYVM_WORK']); work.mkdir(parents=True, exist_ok=True)\n"
        "asyncio.run(build(work))\n"
        "for tag, f in OUTPUTS:\n"
        "    push_file(tag, str(work / f), repo=os.environ['GITHUB_REPOSITORY'], token=os.environ['GITHUB_TOKEN'])\n"
        "    print('published', tag)\n"
    )
    return [Task("hello-publish", os="ubuntu-latest", needs_caps=("python",),
                 jobs=(Job("publish", kind="python", code=code, timeout=300),))]