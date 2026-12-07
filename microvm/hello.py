"""Guest: hello — a ZERO-EXTERNAL-DEPENDENCY leg.

Proves dispatch -> build -> publish with nothing but the gharunner SDK's declarative Jobs: no easyvm
client, no easy-hypervisor, no rootfs builder, and no package upload. It writes a small file inline
(kind=python) and publishes it to a ghcr tag with the SDK's own OCI job (kind=file, action=put) - the
same `gharunner.oci` client used everywhere, not a private reimplementation.
"""
from __future__ import annotations

import os

DISTRO = "hello"
# hello has a single task (no prepare/smoke split), so ci.py gives it its own preset.
TASK_NAMES = ["hello-publish"]


def tasks():
    from gharunner.plan import Task, Job
    # self-contained: write the artifact inline, no import of this package needed on the child
    write = Job("write", kind="python", code=(
        "from pathlib import Path\n"
        "p = Path('evm'); p.mkdir(parents=True, exist_ok=True)\n"
        "(p / 'hello.txt').write_text('hello from easy-vm\\nzero external dependencies\\n')\n"
        "print('wrote', p / 'hello.txt')\n"))
    # publish via the SDK's own OCI file job (runs `python -m gharunner.oci` on the child)
    repo = os.environ.get("GITHUB_REPOSITORY", "owner/repo")
    publish = Job("publish", kind="file", action="put",
                  src="evm/hello.txt",
                  dst=f"ghcr.io/{repo}:rootfs-hello-artifact",
                  token_env="GITHUB_TOKEN", needs=("write",))
    # pull it BACK with the SDK's declarative file GET (proves the round trip through the SDK)
    getback = Job("getback", kind="file", action="get",
                  src=f"ghcr.io/{repo}:rootfs-hello-artifact", dst="evm-in",
                  token_env="GITHUB_TOKEN", needs=("publish",))
    return [Task("hello-publish", os="ubuntu-latest", needs_caps=("python",),
                 jobs=(write, publish, getback))]