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
from gharunner import Workspace


# The easy-hypervisor binary (VMM + serve in ONE) is fetched from that repo's newest successful build
# artifact. Shared by every guest's smoke Task through `toolchain_job`.
EASY_HYPERVISOR_REPO = "easydev-org/easy-hypervisor"


def toolchain_job(name: str = "toolchain", needs: tuple[str, ...] = ()) -> Job:
    """A reusable Job that installs the smoke toolchain on a ubuntu child and fetches easy-hypervisor.
    NOT sudo'd as a whole: `apt-get` uses sudo, but `gh` must run as the job user so it keeps GITHUB_TOKEN
    (a sudo'd gh loses the token and `gh api` fails with exit 100)."""
    tok = os.environ.get("GITHUB_TOKEN", "")
    return Job(name, kind="shell", needs=needs, timeout=900, env={"GITHUB_TOKEN": tok,
                                                                  "GH_TOKEN": tok}, shell=(
        "set -euo pipefail\n"
        "sudo -n chmod 666 /dev/kvm 2>/dev/null || true\n"
        "need=''; for c in zstd ip dnsmasq curl gh; do command -v $c >/dev/null 2>&1 || need=\"$need $c\"; done\n"
        "[ -z \"$need\" ] || (sudo -n apt-get -qq update && sudo -n apt-get -y -qq install --no-install-recommends $need >/dev/null)\n"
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
    repo = os.environ.get("GITHUB_REPOSITORY", "owner/repo")
    mod = _modname(distro)
    # self-provisioning build script (runs on the child; cwd = workspace, microvm/ uploaded here)
    build_code = (
        "print('BUILD: start', flush=True)\n"
        "import asyncio, os, subprocess, sys, traceback\n"
        "from pathlib import Path\n"
        "print('BUILD: cwd', os.getcwd(), flush=True)\n"
        "sys.path.insert(0, os.getcwd())  # temp-file script: add the workspace for `import microvm`\n"
        "# the SDK may not be on PYTHONPATH under sudo; add the checked-out SDK dir explicitly\n"
        "for _p in ('.sdk/sdk', os.path.join(os.getcwd(),'.sdk','sdk')):\n"
        "    if os.path.isdir(_p): sys.path.insert(0,_p)\n"
        "subprocess.run(['sudo','-n','chmod','666','/dev/kvm'], check=False)\n"
        "import os as _os2\n"
        "try:\n"
        "    _fd=_os2.open('/dev/kvm',_os2.O_RDWR); _os2.close(_fd); print('BUILD: kvm rw ok', flush=True)\n"
        "except Exception as _e:\n"
        "    print('BUILD: kvm NOT accessible:', _e, flush=True)\n"
        "# 1) the deprecated daemon is gone: builder uses our Hypervisor (via _lib/vm.py); install the\n"
        "#    easyvm-client *tools* (rootfs/oci helpers) and easy-hypervisor (the VMM).\n"
        "# install to the SYSTEM site so BOTH this user and the root subprocess (easyfsmod runs as\n"
        "# root via sudo) can import easyvm/easyfsmod.\n"
        "subprocess.run(['sudo','-E',sys.executable,'-m','pip','install','--quiet','--break-system-packages',\n"
        "                'git+https://github.com/easydev-org/easyvm-client.git@main',\n"
        "                'git+https://github.com/easydev-org/easyfsmod.git@main'], check=True)\n"
        "# qemu direct on the host (easyfsmod Editor launches the appliance itself; no docker)\n"
        "subprocess.run(['sudo','apt-get','-qq','update'], check=False)\n"
        "subprocess.run(['sudo','apt-get','-y','-qq','install','--no-install-recommends',\n"
        "                'qemu-system-x86','qemu-utils','e2fsprogs','zstd','dnsmasq','iproute2','squashfs-tools'], check=False)\n"
        "# download the newest successful easy-hypervisor build artifact. `gh run download` follows the\n"
        "# blob redirect WITH auth (urllib drops Authorization on cross-host redirect -> 401).\n"
        "import json, urllib.request as U\n"
        "TOK=os.environ.get('GITHUB_TOKEN','')\n"
        "def _api(u):\n"
        "    h={'Accept':'application/vnd.github+json'}\n"
        "    if TOK: h['Authorization']='Bearer '+TOK\n"
        "    return U.urlopen(U.Request(u, headers=h), timeout=60).read()\n"
        "runs=json.loads(_api('https://api.github.com/repos/easydev-org/easy-hypervisor/actions/runs?per_page=30'))\n"
        "rid=next(r['id'] for r in runs['workflow_runs'] if r['name']=='build' and r['conclusion']=='success')\n"
        "os.makedirs('/tmp/eh', exist_ok=True)\n"
        "env2=dict(os.environ); env2['GH_TOKEN']=TOK\n"
        "subprocess.run(['gh','run','download',str(rid),'-R','easydev-org/easy-hypervisor','-D','/tmp/eh'], check=True, env=env2)\n"
        "b=next(Path('/tmp/eh').rglob('easy-hypervisor'))\n"
        "os.chmod(b,0o755); os.environ['EASY_HYPERVISOR']=str(b)\n"
        "# 2) pull the shared microvm kernel the builder expects in the work dir\n"
        "work=Path('evm'); work.mkdir(parents=True,exist_ok=True)\n"

        "import subprocess as sp\n"
        f"repo=os.environ['GITHUB_REPOSITORY']\n"
        "kref=f'ghcr.io/{repo}:microvm-bzImage'\n"
        "r=sp.run([sys.executable,'-m','gharunner.oci','pull',kref,str(work),\n"
        "        '--password',os.environ.get('GITHUB_TOKEN','')])\n"
        "if r.returncode!=0:\n"
        "    sp.run([sys.executable,'-m','gharunner.oci','pull','ghcr.io/easydev-org/easyvm-microvm:microvm-bzImage',\n"
        "            str(work),'--password',os.environ.get('GITHUB_TOKEN','')],check=False)\n"
        "# 2b) pull the ALPINE easyfsmod appliance (disk+kernel) the disk builder boots via qemu.\n"
        "#     easyfsmod reads <work>/<appliance>/{easyfsmod-<appliance>.raw,vmlinuz}; it does NOT fetch.\n"
        "import shutil as _sh, tempfile as _tf\n"
        "app=work/'alpine'; app.mkdir(parents=True,exist_ok=True)\n"
        "efrepo='ghcr.io/easydev-org/easyfsmod'\n"
        "for tag,fn in (('easyfsmod-alpine-disk','easyfsmod-alpine.raw'),('easyfsmod-alpine-kernel','vmlinuz')):\n"
        "    d=_tf.mkdtemp(); sp.run([sys.executable,'-m','gharunner.oci','pull',f'{efrepo}:{tag}',d,'--password',os.environ.get('GITHUB_TOKEN','')],check=True)\n"
        "    got=sorted(Path(d).iterdir())[0]\n"
        "    if str(got).endswith('.zst'):\n"
        "        sp.run(['zstd','-d','-f','-q',str(got),'-o',str(app/fn)],check=True)\n"
        "    else:\n"
        "        _sh.move(str(got), str(app/fn))\n"
        "print('appliance:', [p.name for p in app.iterdir()], flush=True)\n"
        "# 3) run the guest's build()\n"
        "print('BUILD: cwd listing', sorted(os.listdir('.')), flush=True)\n"
        "print('BUILD: microvm exists', os.path.isdir('microvm'), 'files', (os.listdir('microvm') if os.path.isdir('microvm') else None), flush=True)\n"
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
    ws = Workspace.from_dir(".", include=["microvm/*.py", "microvm/**/*.py"])
    return Task(f"{distro}-prepare", os=os_name, needs_caps=("python", "docker", "kvm"),
                jobs=tuple(jobs), upload=ws)


def smoke_task(distro: str, outputs, smoke: dict, *, os_name: str = "ubuntu-latest") -> Task:
    """SMOKE: pull the published tags (SDK file get) -> install the toolchain -> boot + assert.

    Pull is the SDK's `kind=file, action=get` job (same `gharunner.oci` client); the toolchain is the
    shared `toolchain_job()`; boot unfolds any `.zst` and runs `run_smoke()` (easy-hypervisor)."""
    repo = os.environ.get("GITHUB_REPOSITORY", "owner/repo")
    mod = _modname(distro)

    # (tag, full ref). Outputs come from THIS repo; the shared kernel currently lives in the legacy
    # repo (easy-vm has no kernel tag yet), so it is pulled from there until we publish one here.
    KERNEL_REPO = "easydev-org/easyvm-microvm"
    want = [(t, f"ghcr.io/{repo}:{t}") for t, _ in outputs]
    # Kernel FILES already produced by an OUTPUT (e.g. netbsd-MICROVM comes from
    # rootfs-netbsd-minimal-MICROVM) so we do not pull it twice.
    have_files = {f for _t, f in outputs}
    # BSD kernels are NOT always in this guest's OUTPUTS (freebsd publishes only the disk). The kernel
    # named in `-kernel` is pulled from the legacy repo so the smoke boot has it. Linux uses the shared
    # microvm-bzImage; the BSDs each name their own kernel in the args.
    for kern in ("microvm-bzImage", "freebsd-kern.bin", "netbsd-MICROVM"):
        if kern in have_files:
            continue
        if any(kern in str(a) for a in smoke.get("args", [])):
            want.append((kern, f"ghcr.io/{KERNEL_REPO}:{kern}"))
            have_files.add(kern)
    pulls = [Job(f"pull-{tag}", kind="file", action="get",
                 src=ref, dst="evm", token_env="GITHUB_TOKEN")
             for tag, ref in want]
    toolchain = toolchain_job(needs=tuple(j.name for j in pulls))
    boot_code = (
        "import asyncio, os, pathlib, subprocess, sys\n"
        "sys.path.insert(0, os.getcwd())\n"
        f"from {mod} import SMOKE\n"
        "from microvm._lib.hypervisor import run_smoke\n"
        "work = pathlib.Path('evm'); work.mkdir(parents=True, exist_ok=True)\n"
        "# unfold any *.zst the SDK pulled back into the plain disk the guest boots\n"
        "for z in work.glob('*.zst'):\n"
        "    subprocess.run(['zstd','-d','--sparse','-f',str(z),'-o',str(z.with_suffix(''))],check=True)\n"
        "asyncio.run(run_smoke(work, SMOKE, binary='/usr/local/bin/easy-hypervisor'))\n"
    )
    boot = Job("boot", kind="python", code=boot_code, timeout=2700, needs=("toolchain",))
    ws = Workspace.from_dir(".", include=["microvm/*.py", "microvm/**/*.py"])
    return Task(f"{distro}-smoke", os=os_name, needs=(f"{distro}-prepare",),
                needs_caps=("kvm",), jobs=tuple(pulls) + (toolchain, boot), upload=ws)


def guest_tasks(distro: str, build, outputs, smoke: dict, *, os_name: str = "ubuntu-latest") -> list[Task]:
    """The full flow for one guest: [prepare_task, smoke_task]. Guests call only this."""
    return [prepare_task(distro, build, outputs, os_name=os_name),
            smoke_task(distro, outputs, smoke, os_name=os_name)]


