"""Task factories for a guest: toolchain_job / prepare_task / smoke_task / guest_tasks.
Kept separate from hypervisor.py so the VM client (imported by the builders) does not pull in
gharunner. These compose declarative SDK Jobs; the smoke boot imports run_smoke from hypervisor."""
from __future__ import annotations
import os

# ============================ the two-Task flow, as a factory ============================
#
# A guest module passes its build() coroutine, its OUTPUTS, and its SMOKE data here and gets back the two
# Tasks (prepare -> smoke). The Jobs run ON a runner: prepare imports this guest module, awaits build(),
# and pushes each produced file; smoke pulls the tags, boots with easy-hypervisor, and asserts on SMOKE.
# No EASYEMU_* env, no easyemu_run: the smoke Job imports microvm._lib.hypervisor.Hypervisor directly.

from gharunner.plan import Task, Job


# The easy-hypervisor binary (VMM + serve in ONE) is fetched from that repo's newest successful build
# artifact. Shared by every guest's smoke Task through `toolchain_job`.
EASY_HYPERVISOR_REPO = "easydev-org/easy-hypervisor"


def toolchain_job(name: str = "toolchain", needs: tuple[str, ...] = ()) -> Job:
    """A reusable Job that installs the smoke toolchain on a ubuntu child: zstd/ip/dnsmasq/curl/gh, then
    downloads easy-hypervisor's newest build artifact to /usr/local/bin/easy-hypervisor. Every guest's
    smoke Task includes this instead of inlining the same shell."""
    return Job(name, kind="shell", needs=needs, timeout=900, shell=(
        "set -euo pipefail\n"
        "sudo chmod 666 /dev/kvm 2>/dev/null || true\n"
        "need=''; for c in zstd ip dnsmasq curl gh; do command -v $c >/dev/null 2>&1 || need=\"$need $c\"; done\n"
        "[ -z \"$need\" ] || (apt-get -qq update && apt-get -y -qq install --no-install-recommends $need >/dev/null)\n"
        f"run=$(gh api 'repos/{EASY_HYPERVISOR_REPO}/actions/runs?per_page=20' "
        "--jq '[.workflow_runs[]|select(.name==\"build\" and .conclusion==\"success\")][0].id')\n"
        f"gh run download \"$run\" -R {EASY_HYPERVISOR_REPO} -D /tmp/eh\n"
        "install -m755 \"$(find /tmp/eh -type f -name easy-hypervisor | head -1)\" /usr/local/bin/easy-hypervisor\n"
        "easy-hypervisor --version"))


def _modname(distro: str) -> str:
    return "microvm." + distro.replace("-", "_")


def prepare_task(distro: str, build, outputs, *, os_name: str = "ubuntu-latest") -> Task:
    """PREPARE: build the guest (call its build()) then publish each OUTPUT to its ghcr tag.

    The child is a bare runner; this Task SHIPS the microvm package to it (Task.upload) and the build
    Job self-provisions the runtime the builder needs: the easyvm-client tools (pip), easy-hypervisor
    (the VMM, replacing the deprecated daemon), and the shared kernel. Building needs docker + /dev/kvm.
    Publishing is the SDK's declarative `kind=file, action=put` (same OCI client as everywhere)."""
    from gharunner import Workspace
    repo = os.environ.get("GITHUB_REPOSITORY", "owner/repo")
    mod = _modname(distro)
    # self-provisioning build script (runs on the child; cwd = workspace, microvm/ uploaded here)
    build_code = (
        "print('BUILD: start', flush=True)\n"
        "import asyncio, os, subprocess, sys, traceback\n"
        "from pathlib import Path\n"
        "print('BUILD: cwd', os.getcwd(), flush=True)\n"
        "subprocess.run(['sudo','chmod','666','/dev/kvm'], check=False)\n"
        "# 1) the deprecated daemon is gone: builder uses our Hypervisor (via _lib/vm.py); install the\n"
        "#    easyvm-client *tools* (rootfs/oci helpers) and easy-hypervisor (the VMM).\n"
        "subprocess.run([sys.executable,'-m','pip','install','--quiet',\n"
        "                'git+https://github.com/easydev-org/easyvm-client.git@main'], check=True)\n"
        "# easiest: the public latest release asset, if present; else the newest successful build artifact\n"
        "import json, urllib.request as U\n"
        "TOK=os.environ.get('GITHUB_TOKEN','')\n"
        "def _hdr():\n"
        "    h={'Accept':'application/vnd.github+json'}\n"
        "    if TOK: h['Authorization']='Bearer '+TOK\n"
        "    return h\n"
        "def _get(u):\n"
        "    return U.urlopen(U.Request(u, headers=_hdr()), timeout=60).read()\n"
        "os.makedirs('/tmp/eh', exist_ok=True)\n"
        "runs=json.loads(_get('https://api.github.com/repos/easydev-org/easy-hypervisor/actions/runs?per_page=30'))\n"
        "rid=next(r['id'] for r in runs['workflow_runs'] if r['name']=='build' and r['conclusion']=='success')\n"
        "arts=json.loads(_get(f'https://api.github.com/repos/easydev-org/easy-hypervisor/actions/runs/{rid}/artifacts'))\n"
        "aid=arts['artifacts'][0]['archive_download_url']\n"
        "data=U.urlopen(U.Request(aid, headers=_hdr()), timeout=120).read()\n"
        "import io, zipfile\n"
        "zipfile.ZipFile(io.BytesIO(data)).extractall('/tmp/eh')\n"
        "b=next(Path('/tmp/eh').rglob('easy-hypervisor'))\n"
        "os.chmod(b,0o755); os.environ['EASY_HYPERVISOR']=str(b)\n"
        "# 2) pull the shared microvm kernel the builder expects in the work dir\n"
        "work=Path('evm'); work.mkdir(parents=True,exist_ok=True)\n"
        "from gharunner import Orchestrator  # not used; kernel pulled via SDK oci below\n"
        "import subprocess as sp\n"
        f"repo=os.environ['GITHUB_REPOSITORY']\n"
        "sp.run([sys.executable,'-m','gharunner.oci','pull',f'ghcr.io/{repo}:microvm-bzImage',str(work),\n"
        "        '--password',os.environ.get('GITHUB_TOKEN','')],check=False)\n"
        "# 3) run the guest's build()\n"
        f"print('BUILD: importing {mod}', flush=True)\n"
        f"from {mod} import build\n"
        "print('BUILD: running build()', flush=True)\n"
        "asyncio.run(build(work))\n"
        "print('BUILD: done ->', work, flush=True)\n"
    )
    tok = os.environ.get("GITHUB_TOKEN", "")
    jobs = [Job("build", kind="python", code=build_code, timeout=3600,
                env={"GITHUB_TOKEN": tok})]
    for tag, f in outputs:
        jobs.append(Job(f"publish-{tag}", kind="file", action="put",
                        src=f"evm/{f}", dst=f"ghcr.io/{repo}:{tag}",
                        token_env="GITHUB_TOKEN", needs=("build",)))
    ws = Workspace.from_dir(".", include=["microvm/**/*.py"])
    return Task(f"{distro}-prepare", os=os_name, needs_caps=("python", "docker", "kvm"),
                jobs=tuple(jobs), upload=ws)


def smoke_task(distro: str, outputs, smoke: dict, *, os_name: str = "ubuntu-latest") -> Task:
    """SMOKE: pull the published tags (SDK file get) -> install the toolchain -> boot + assert.

    Pull is the SDK's `kind=file, action=get` job (same `gharunner.oci` client); the toolchain is the
    shared `toolchain_job()`; boot unfolds any `.zst` and runs `run_smoke()` (easy-hypervisor)."""
    repo = os.environ.get("GITHUB_REPOSITORY", "owner/repo")
    mod = _modname(distro)

    pull_tags = [t for t, _ in outputs]
    if any("microvm-bzImage" in str(a) for a in smoke.get("args", [])) and "microvm-bzImage" not in pull_tags:
        pull_tags.append("microvm-bzImage")
    pulls = [Job(f"pull-{tag}", kind="file", action="get",
                 src=f"ghcr.io/{repo}:{tag}", dst="evm", token_env="GITHUB_TOKEN")
             for tag in pull_tags]
    toolchain = toolchain_job(needs=tuple(j.name for j in pulls))
    boot_code = (
        "import asyncio, pathlib, subprocess\n"
        f"from {mod} import SMOKE\n"
        "from microvm._lib.hypervisor import run_smoke\n"
        "work = pathlib.Path('evm'); work.mkdir(parents=True, exist_ok=True)\n"
        "# unfold any *.zst the SDK pulled back into the plain disk the guest boots\n"
        "for z in work.glob('*.zst'):\n"
        "    subprocess.run(['zstd','-d','--sparse','-f',str(z),'-o',str(z.with_suffix(''))],check=True)\n"
        "asyncio.run(run_smoke(work, SMOKE, binary='/usr/local/bin/easy-hypervisor'))\n"
    )
    boot = Job("boot", kind="python", code=boot_code, timeout=2700, needs=("toolchain",))
    return Task(f"{distro}-smoke", os=os_name, needs=(f"{distro}-prepare",),
                needs_caps=("kvm",), jobs=tuple(pulls) + (toolchain, boot))


def guest_tasks(distro: str, build, outputs, smoke: dict, *, os_name: str = "ubuntu-latest") -> list[Task]:
    """The full flow for one guest: [prepare_task, smoke_task]. Guests call only this."""
    return [prepare_task(distro, build, outputs, os_name=os_name),
            smoke_task(distro, outputs, smoke, os_name=os_name)]


