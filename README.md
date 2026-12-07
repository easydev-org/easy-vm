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
│   ├── _common.py               prepare_task() + smoke_task() factories (the real flow)
│   ├── alpine_minimal.py        DISTRO/BUILD_SCRIPT/BUILD_ENV/OUTPUTS/WALKTHROUGH + tasks()
│   ├── arch_i3.py
│   ├── arch_gnome.py
│   ├── freebsd_minimal.py
│   └── … (38 guests)
├── prepare/<guest>/             the OLD per-guest scripts, reused unchanged
│   ├── prepare.py               (build + publish; kept as the reference the Tasks reproduce)
│   └── walkthrough.py           (boot + assert; driven by the smoke Task via easy-hypervisor)
└── .github/                     the OLD builder scripts (bootdistro.py, archboot.py, …) + assets
```

## The flow per guest (two Tasks)

| Task | what it does | where |
|---|---|---|
| `<guest>-prepare` | run the repo's own builder (`BUILD_SCRIPT` + `BUILD_ENV`), then push each produced file to its ghcr tag (`OUTPUTS`) | ubuntu runner, python |
| `<guest>-smoke`   | pull those tags, boot with **easy-hypervisor** (VMM + `serve` control plane in one binary), run the walkthrough, assert the console/agent, stop | ubuntu runner, `/dev/kvm` |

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

Drop a new `microvm/<name>.py` with `DISTRO`, `BUILD_SCRIPT`, `BUILD_ENV`, `OUTPUTS`, `WALKTHROUGH`
and a `tasks()` returning `prepare_task(...)` + `smoke_task(...)`. `__init__.py` discovers it, `ci.py`
adds it to `microvm.all`, and a `microvm.<name>` preset appears automatically.