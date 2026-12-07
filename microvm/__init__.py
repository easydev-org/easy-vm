"""microvm family: one module per buildable guest (alpine-minimal, arch-gnome, freebsd-minimal, ...).

Every module here exposes ``DISTRO`` (its id), ``outputs`` (tag -> file it publishes) and ``tasks()``,
which returns the two-Task flow for that guest:

    prepare  - build the rootfs (the repo's own .github builder) and push each file to its ghcr tag
    smoke    - pull those tags, boot with easy-hypervisor, assert the guest console/agent, stop

`ci.py` imports this package, calls ``all_tasks()`` to collect EVERY guest's tasks into one Plan, and
exposes presets. Nothing here knows about relays or GitHub runners: a Task just declares its Jobs.
"""
from __future__ import annotations

import importlib
import pkgutil

from gharunner.plan import Task

# discover every <distro>.py in this package (except __init__) and collect its tasks()
MODULES = sorted(m.name for m in pkgutil.iter_modules(__path__) if not m.name.startswith("_"))


def _load(name):
    return importlib.import_module(f"{__name__}.{name}")


def all_tasks() -> list[Task]:
    """Every guest's tasks, in module order. ci.py uses this to build the whole Plan."""
    out: list[Task] = []
    for name in MODULES:
        mod = _load(name)
        out.extend(mod.tasks())
    return out


def distros() -> list[str]:
    """The DISTRO id of every module (for presets / dispatch names)."""
    return [_load(n).DISTRO for n in MODULES]
