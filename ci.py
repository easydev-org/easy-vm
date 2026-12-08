#!/usr/bin/env python3
"""easy-vm / microvm — THE one orchestration file.

Every guest (alpine-minimal, arch-i3, arch-gnome, freebsd-minimal, netbsd-minimal, ...) is a module under
`microvm/`, each exposing `tasks()` = the two-Task flow (prepare -> smoke). This file collects ALL of
them into one Plan and defines PRESETS, so a dispatch can run:

    all              every guest (prepare + smoke)
    microvm.alpine-minimal   one guest (its prepare + smoke)
    microvm.minimal          all *-minimal guests
    microvm.arch             all arch-* desktops
    microvm.bsd              freebsd + netbsd
    <task-name>              a single Task (e.g. arch-i3-prepare)

The OSes live HERE (Task(os=...)), not in any YAML. Trigger a subset by name / preset; nothing about
runners, relays or tunnels appears in the workflow.
"""
from __future__ import annotations

import asyncio

from gharunner import AsyncOrchestrator
from gharunner.plan import Plan

from microvm import all_tasks, distros


def _tasks_of(d: str) -> list[str]:
    """The Task names belonging to a distro: its module's TASK_NAMES if declared, else prepare+smoke."""
    from microvm import _load  # noqa: F401  (discovery helper)
    import importlib, microvm
    mod = importlib.import_module("microvm." + d.replace("-", "_"))
    names = getattr(mod, "TASK_NAMES", None)
    return list(names) if names else [f"{d}-prepare", f"{d}-smoke"]


def build_plan() -> Plan:
    plan = Plan()
    for t in all_tasks():
        plan.add(t)

    # ---- presets: named groups you can dispatch by name ----
    plan.preset("microvm.all", [t for d in distros() for t in _tasks_of(d)])

    # SMOKE-ONLY PRESETS: boot the ALREADY-PUBLISHED disk (from ghcr) WITHOUT re-running prepare. This
    # is a property of the PRESET (no_deps=True), not a task-name suffix: `no_deps` tells the scheduler
    # the prepare dependency is satisfied externally, so it is skipped.
    plan.preset("microvm.smoke-only.linux-nodesktop",
                [t for d in ["alpine-minimal", "arch-minimal", "debian-minimal", "fedora-minimal",
                             "nixos-minimal", "opensuse-minimal", "ubuntu-minimal", "void-minimal",
                             "void-musl-minimal"] if d in distros() for t in _tasks_of(d) if t.endswith("-smoke")],
                no_deps=True)

    minimal = [d for d in distros() if d.endswith("-minimal") or d in
               ("alpine-minimal", "debian-minimal", "fedora-minimal", "nixos-minimal",
                "opensuse-minimal", "ubuntu-minimal", "void-minimal", "void-musl-minimal")]
    arch = [d for d in distros() if d.startswith("arch-")]
    bsd = [d for d in distros() if d.startswith(("freebsd", "netbsd"))]
    tiny = [d for d in distros() if d.startswith(("unikraft", "wasm", "wamr"))]

    plan.preset("microvm.minimal", [t for d in minimal for t in _tasks_of(d)])

    # Linux NON-desktop distros only: the plain OS minimals - NOT arch desktops, NOT BSD, NOT unikernels.
    linux_nodesktop = ["alpine-minimal", "arch-minimal", "debian-minimal", "fedora-minimal",
                       "nixos-minimal", "opensuse-minimal", "ubuntu-minimal", "void-minimal",
                       "void-musl-minimal"]
    plan.preset("microvm.linux-nodesktop", [t for d in linux_nodesktop if d in distros()
                                            for t in _tasks_of(d)])
    plan.preset("microvm.arch", [t for d in arch for t in _tasks_of(d)])
    plan.preset("microvm.bsd", [t for d in bsd for t in _tasks_of(d)])
    plan.preset("microvm.smoke-only.bsd",
                [t for d in bsd for t in _tasks_of(d) if t.endswith("-smoke")], no_deps=True)
    plan.preset("microvm.tiny", [t for d in tiny for t in _tasks_of(d)])

    plan.preset("hello", ["hello-publish"])

    # each individual guest is also a preset: microvm.<distro> = that guest's two Tasks
    for d in distros():
        plan.preset(f"microvm.{d}", _tasks_of(d))
        # per-guest smoke-only: boot this guest's ALREADY-PUBLISHED disk, skip prepare
        plan.preset(f"microvm.smoke-only.{d}",
                    [t for t in _tasks_of(d) if t.endswith("-smoke")], no_deps=True)
    return plan


async def main() -> int:
    plan = build_plan()
    print("guests:", len(distros()), "| presets:", sorted(plan.presets))
    # no_deps is a PRESET property (e.g. microvm.smoke-only.* boot already-published disks and skip
    # prepare). plan.run derives it from the selected preset; no target-name parsing here.
    async with AsyncOrchestrator.from_env() as o:      # GHA_CONTROL is set by the workflow
        results = await plan.run(o)                    # targets from GHA_TARGETS (all | preset | task)
    ok = True
    for name, tr in results.items():
        state = "SKIPPED" if tr.skipped else ("ok" if tr.ok else "FAILED")
        print(f"  {name:32s} {state} {tr.error[:80]}")
        ok = ok and tr.ok
        # on failure, dump each job's tail so the real error is visible in the orchestrator log
        if not tr.ok and not tr.skipped:
            for jn, jr in tr.jobs.items():
                if jr.ok:
                    continue
                print(f"    --- {jn} (error={jr.error!r}, exit={getattr(jr.result,'exit',None)}, "
                      f"result.error={getattr(jr.result,'error','')!r}) ---")
                out = jr.result.output if jr.result else []
                for ln in out[-40:]:
                    print("      " + ln)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))