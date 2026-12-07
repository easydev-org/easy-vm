# easy-vm

Guest images (microvm guests: root filesystems, kernels, serial consoles) expressed as a single Python
orchestration on top of [gha-runner](https://github.com/easydev-org/gha-runner). This is a faithful
translation of the old per-artifact GitHub workflows (one workflow per guest) into ONE `ci.py` + ONE
workflow, with every guest defined as a module of Tasks.

## The shape

```
easy-vm/
├── .github/workflows/ci.yml     THE only workflow (workflow_dispatch + nightly). No runners in YAML.
├── ci.py                        THE orchestration: imports every guest, builds the Plan + presets.
├── microvm/                     the microvm family (one module per guest)
│   ├── __init__.py              auto-discovers every <guest>.py, exposes all_tasks() / distros()
│   ├── _lib/                    SHARED LIBRARY (not .github): rootfs builders + hypervisor + oci
│   │   ├── bootdistro.py argboot.py freebsd.py netbsd.py nixos.py … (the real builders, reused)
│   │   ├── hypervisor.py        boot easy-hypervisor, tail console, assert, agent-exec, screenshot
│   │   ├── oci.py               push_file / pull (ghcr tag I/O)
│   │   └── agentboot.py agentdisk.py seedboot.py … (builder helpers)
│   ├── alpine_minimal.py        build() + OUTPUTS + SMOKE (boot recipe/asserts as data) + tasks()
│   ├── arch_i3.py  arch_gnome.py  freebsd_minimal.py  …
│   └── … (38 guests)
└── .github/workflows/ci.yml     THE only workflow
```

## The flow per guest (two Tasks)

| Task | what it does | where |
|---|---|---|
| `<guest>-prepare` | call the guest's `build()` (which drives the shared builder in `microvm/_lib/`), then `push_file` each produced file to its ghcr tag (`OUTPUTS`) | ubuntu runner, python |
| `<guest>-smoke`   | pull those tags, boot with **easy-hypervisor** (VMM + `serve` in one binary) via `_lib/hypervisor.py`, assert on the guest's `SMOKE` data (console waits, agent exec, screenshot), stop | ubuntu runner, `/dev/kvm` |

`SMOKE` (boot `args`, console `waits`, `settle`, `screenshot`/`agent_exec` flags, `disk`) is the distilled
data from the old `walkthrough.py`; the walkthroughs are gone. The old `easyemu_run`/`easyemu_launch`
shims and the `EASYEMU_BIN`/`EASY_HYPERVISOR_BIN` env are removed - `_lib/hypervisor.py` talks to
easy-hypervisor directly.

The OSes and capabilities live in Python (`Task(os=..., needs_caps=...)`); the workflow names none.

## Dispatching a subset

The workflow forwards `targets` → `GHA_TARGETS` → `plan.run()`, so one dispatch runs a slice:

| `targets` | runs |
|---|---|
| `all` | every guest (prepare + smoke) |
| `microvm.minimal` | all `*-minimal` guests |
| `microvm.arch` | every `arch-*` desktop |
| `microvm.bsd` | freebsd + netbsd |
| `microvm.arch-i3` | one guest (its prepare + smoke) |
| `arch-i3-prepare` | one Task |

```bash
gh workflow run ci.yml -f targets=microvm.bsd
```

## Adding a guest

Drop a new `microvm/<name>.py` with `DISTRO`, `BUILD_SCRIPT`/`BUILD_PARAM`/`BUILD_VALUE`, `OUTPUTS`,
`SMOKE`, and a `build()` that drives the shared builder; `tasks()` returns `SMOKE_TASK(...)`. `__init__.py`
discovers it, `ci.py` adds it to `microvm.all`, and a `microvm.<name>` preset appears automatically.