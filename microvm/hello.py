"""Guest: hello — a ZERO-EXTERNAL-DEPENDENCY leg.

Proves dispatch -> build -> publish with nothing but the gharunner SDK's declarative Jobs: no easyvm
client, no easy-hypervisor, no rootfs builder. It writes a small file (kind=python) and publishes it to
a ghcr tag with the SDK's own OCI job (kind=file, action=put) - the same `gharunner.oci` client used
everywhere, not a private reimplementation. Paths are RELATIVE to the child's workspace (the agent's
cwd); the token comes from the runner's GITHUB_TOKEN via the Job's token_env.
"""
from __future__ import annotations

import asyncio
import os
import pathlib

DISTRO = "hello"
OCI_TAG = "rootfs-hello-artifact"


async def build(work: pathlib.Path) -> None:
    work = pathlib.Path(work)
    (work / "hello.txt").write_text(
        "hello from easy-vm\n"
        "produced and published with ZERO external dependencies\n"
        "via the gharunner SDK's declarative file/oci job\n")


def tasks():
    from gharunner.plan import Task, Job
    write = Job("write", kind="python", code=(
        "import asyncio\n"
        "from pathlib import Path\n"
        "from microvm.hello import build\n"
        "work = Path('evm'); work.mkdir(parents=True, exist_ok=True)\n"
        "asyncio.run(build(work))\n"
        "print('wrote', work / 'hello.txt')\n"))
    # dst resolves the repo on the ORCHESTRATOR (this Python runs there) and is a fixed string on the child
    repo = os.environ.get("GITHUB_REPOSITORY", "owner/repo")
    publish = Job("publish", kind="file", action="put",
                  src="evm/hello.txt",
                  dst=f"ghcr.io/{repo}:{OCI_TAG}",
                  token_env="GITHUB_TOKEN", needs=("write",))
    return [Task("hello-publish", os="ubuntu-latest", needs_caps=("python",),
                 jobs=(write, publish))]